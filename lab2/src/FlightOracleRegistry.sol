// SPDX-License-Identifier: MIT
pragma solidity ^0.8.24;

import {AccessControl} from "@openzeppelin/contracts/access/AccessControl.sol";
import {Pausable} from "@openzeppelin/contracts/utils/Pausable.sol";
import {ReentrancyGuard} from "@openzeppelin/contracts/utils/ReentrancyGuard.sol";
import {IFlightOracleRegistry} from "./interfaces/IFlightOracleRegistry.sol";

/// @title FlightOracleRegistry
/// @notice Multi-source (M-of-N) flight oracle, dispute resolution with slashing, and ML model audit registry.
contract FlightOracleRegistry is IFlightOracleRegistry, AccessControl, Pausable, ReentrancyGuard {
    bytes32 public constant PAUSER_ROLE = keccak256("PAUSER_ROLE");
    bytes32 public constant ORACLE_ROLE = keccak256("ORACLE_ROLE");
    bytes32 public constant ARBITER_ROLE = keccak256("ARBITER_ROLE");

    uint16 public constant DELAY_THRESHOLD_MIN = 60;

    struct ModelMeta {
        string version;
        string ipfsCid;
        uint64 registeredAt;
        bool active;
    }

    struct FlightReport {
        uint8 delayedVotes;
        uint8 onTimeVotes;
        uint16 lastDelayMin;
        uint64 quorumReachedAt;
        bool finalizedDelayed;
        bool disputed;
        bool disputeResolved;
        string modelVersion;
        bytes32 inputHash;
    }

    struct Dispute {
        address challenger;
        uint96 stake;
        string evidenceCid;
    }

    uint8 public quorum;
    uint64 public challengeWindow;
    uint96 public immutable DISPUTE_STAKE;
    uint96 public immutable DISPUTE_BONUS;
    uint256 public oracleSlashPool;

    mapping(bytes32 => ModelMeta) public models;
    mapping(bytes32 => FlightReport) public flightReports;
    mapping(bytes32 => mapping(address => bool)) public hasVoted;
    mapping(bytes32 => Dispute) public disputes;

    event ModelRegistered(bytes32 indexed modelHash, string version, string ipfsCid);
    event ModelStatusChanged(bytes32 indexed modelHash, bool active);
    event ObservationSubmitted(
        bytes32 indexed flightId,
        address indexed oracle,
        uint16 delayMin,
        string modelVersion,
        bytes32 inputHash
    );
    event QuorumReached(bytes32 indexed flightId, bool delayed, uint64 challengeEndsAt);
    event DisputeOpened(bytes32 indexed flightId, address indexed challenger, uint96 stake, string evidenceCid);
    event DisputeResolved(bytes32 indexed flightId, bool challengerWon, bool finalDelayed, uint256 rewardPaid);
    event OracleReplaced(address indexed oldOracle, address indexed newOracle);
    event OracleSlashPoolFunded(address indexed sender, uint256 amount);
    event QuorumUpdated(uint8 oldQuorum, uint8 newQuorum);
    event ChallengeWindowUpdated(uint64 oldWindow, uint64 newWindow);

    error ZeroHash();
    error EmptyString();
    error ZeroAddress();
    error ModelAlreadyRegistered(bytes32 modelHash);
    error ModelNotFound(bytes32 modelHash);
    error DuplicateOracleVote(bytes32 flightId, address oracle);
    error QuorumAlreadyReached(bytes32 flightId);
    error QuorumNotReached(bytes32 flightId);
    error ChallengeWindowClosed(bytes32 flightId);
    error InsufficientDisputeStake(uint96 required, uint256 sent);
    error DisputeAlreadyOpened(bytes32 flightId);
    error NoActiveDispute(bytes32 flightId);
    error InvalidQuorum(uint8 q);
    error TransferFailed();

    /// @notice Initializes oracle registry with quorum, challenge window, and dispute stake parameters.
    constructor(
        address admin,
        uint8 quorum_,
        uint64 challengeWindow_,
        uint96 disputeStake_,
        uint96 disputeBonus_
    ) {
        if (admin == address(0)) revert ZeroAddress();
        if (quorum_ == 0) revert InvalidQuorum(quorum_);
        _grantRole(DEFAULT_ADMIN_ROLE, admin);
        _grantRole(PAUSER_ROLE, admin);
        _grantRole(ARBITER_ROLE, admin);
        quorum = quorum_;
        challengeWindow = challengeWindow_;
        DISPUTE_STAKE = disputeStake_;
        DISPUTE_BONUS = disputeBonus_;
    }

    /// @notice Funds the oracle slash/bonus pool used to reward successful dispute challengers.
    function fundSlashPool() external payable {
        if (msg.value == 0) revert InsufficientDisputeStake(1, 0);
        oracleSlashPool += msg.value;
        emit OracleSlashPoolFunded(msg.sender, msg.value);
    }

    /// @notice Registers an ML model version with its SHA-256 hash and IPFS CID for auditability.
    function registerModel(
        string calldata version,
        bytes32 modelHash,
        string calldata ipfsCid
    ) external onlyRole(DEFAULT_ADMIN_ROLE) {
        if (modelHash == bytes32(0)) revert ZeroHash();
        if (bytes(version).length == 0 || bytes(ipfsCid).length == 0) revert EmptyString();
        if (models[modelHash].registeredAt != 0) revert ModelAlreadyRegistered(modelHash);

        models[modelHash] = ModelMeta({
            version: version,
            ipfsCid: ipfsCid,
            registeredAt: uint64(block.timestamp),
            active: true
        });
        emit ModelRegistered(modelHash, version, ipfsCid);
    }

    /// @notice Activates or deactivates a registered ML model hash.
    function setModelActive(bytes32 modelHash, bool active) external onlyRole(DEFAULT_ADMIN_ROLE) {
        if (models[modelHash].registeredAt == 0) revert ModelNotFound(modelHash);
        models[modelHash].active = active;
        emit ModelStatusChanged(modelHash, active);
    }

    /// @notice Submits a flight delay observation from an authorized oracle source along with model version & input hash.
    function submitObservation(
        bytes32 flightId,
        uint16 delayMin,
        string calldata modelVersion,
        bytes32 inputHash
    ) external onlyRole(ORACLE_ROLE) whenNotPaused {
        if (flightId == bytes32(0) || inputHash == bytes32(0)) revert ZeroHash();
        if (bytes(modelVersion).length == 0) revert EmptyString();

        FlightReport storage rep = flightReports[flightId];
        if (rep.quorumReachedAt != 0) revert QuorumAlreadyReached(flightId);
        if (hasVoted[flightId][msg.sender]) revert DuplicateOracleVote(flightId, msg.sender);

        hasVoted[flightId][msg.sender] = true;
        rep.lastDelayMin = delayMin;
        rep.modelVersion = modelVersion;
        rep.inputHash = inputHash;

        bool isDelayed = delayMin >= DELAY_THRESHOLD_MIN;
        if (isDelayed) {
            rep.delayedVotes += 1;
        } else {
            rep.onTimeVotes += 1;
        }

        emit ObservationSubmitted(flightId, msg.sender, delayMin, modelVersion, inputHash);

        if (rep.delayedVotes >= quorum || rep.onTimeVotes >= quorum) {
            rep.quorumReachedAt = uint64(block.timestamp);
            rep.finalizedDelayed = rep.delayedVotes >= quorum;
            emit QuorumReached(flightId, rep.finalizedDelayed, rep.quorumReachedAt + challengeWindow);
        }
    }

    /// @notice Opens a dispute during the challenge window with stake and IPFS evidence CID.
    function openDispute(bytes32 flightId, string calldata evidenceCid) external payable whenNotPaused {
        if (bytes(evidenceCid).length == 0) revert EmptyString();
        FlightReport storage rep = flightReports[flightId];
        if (rep.quorumReachedAt == 0) revert QuorumNotReached(flightId);
        if (rep.disputed) revert DisputeAlreadyOpened(flightId);
        if (block.timestamp > rep.quorumReachedAt + challengeWindow) {
            revert ChallengeWindowClosed(flightId);
        }
        if (msg.value < DISPUTE_STAKE) revert InsufficientDisputeStake(DISPUTE_STAKE, msg.value);

        rep.disputed = true;
        disputes[flightId] = Dispute({
            challenger: msg.sender,
            stake: uint96(msg.value),
            evidenceCid: evidenceCid
        });

        emit DisputeOpened(flightId, msg.sender, uint96(msg.value), evidenceCid);
    }

    /// @notice Resolves an open dispute; refunds stake + oracle slash bonus if challenger is right.
    function resolveDispute(bytes32 flightId, bool actualDelayed) external nonReentrant onlyRole(ARBITER_ROLE) {
        FlightReport storage rep = flightReports[flightId];
        if (!rep.disputed || rep.disputeResolved) revert NoActiveDispute(flightId);

        Dispute memory disp = disputes[flightId];
        bool challengerWon = (actualDelayed != rep.finalizedDelayed);

        rep.finalizedDelayed = actualDelayed;
        rep.disputeResolved = true;

        uint256 payout = 0;
        if (challengerWon) {
            uint256 bonus = oracleSlashPool >= DISPUTE_BONUS ? DISPUTE_BONUS : oracleSlashPool;
            oracleSlashPool -= bonus;
            payout = uint256(disp.stake) + bonus;

            emit DisputeResolved(flightId, true, actualDelayed, payout);

            (bool ok,) = payable(disp.challenger).call{value: payout}("");
            if (!ok) revert TransferFailed();
        } else {
            oracleSlashPool += disp.stake;
            emit DisputeResolved(flightId, false, actualDelayed, 0);
        }
    }

    /// @notice Replaces a compromised or deprecated oracle address.
    function replaceOracle(address oldOracle, address newOracle) external onlyRole(DEFAULT_ADMIN_ROLE) {
        if (oldOracle == address(0) || newOracle == address(0)) revert ZeroAddress();
        _revokeRole(ORACLE_ROLE, oldOracle);
        _grantRole(ORACLE_ROLE, newOracle);
        emit OracleReplaced(oldOracle, newOracle);
    }

    /// @notice Updates the required oracle quorum.
    function setQuorum(uint8 newQuorum) external onlyRole(DEFAULT_ADMIN_ROLE) {
        if (newQuorum == 0) revert InvalidQuorum(newQuorum);
        uint8 old = quorum;
        quorum = newQuorum;
        emit QuorumUpdated(old, newQuorum);
    }

    /// @notice Updates the dispute challenge window duration in seconds.
    function setChallengeWindow(uint64 newWindow) external onlyRole(DEFAULT_ADMIN_ROLE) {
        uint64 old = challengeWindow;
        challengeWindow = newWindow;
        emit ChallengeWindowUpdated(old, newWindow);
    }

    /// @notice Pauses oracle submissions and new disputes.
    function pause() external onlyRole(PAUSER_ROLE) {
        _pause();
    }

    /// @notice Unpauses oracle submissions and disputes.
    function unpause() external onlyRole(PAUSER_ROLE) {
        _unpause();
    }

    /// @inheritdoc IFlightOracleRegistry
    function isModelActive(bytes32 modelHash) external view override returns (bool) {
        return models[modelHash].active;
    }

    /// @inheritdoc IFlightOracleRegistry
    function isFlightFinalized(bytes32 flightId)
        external
        view
        override
        returns (bool finalized, bool delayed, bool disputed)
    {
        FlightReport storage rep = flightReports[flightId];
        if (rep.quorumReachedAt == 0) {
            return (false, false, false);
        }
        if (rep.disputed && !rep.disputeResolved) {
            return (false, rep.finalizedDelayed, true);
        }
        if (!rep.disputed && block.timestamp <= rep.quorumReachedAt + challengeWindow) {
            return (false, rep.finalizedDelayed, false);
        }
        return (true, rep.finalizedDelayed, rep.disputed);
    }
}
