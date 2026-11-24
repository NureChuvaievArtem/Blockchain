// SPDX-License-Identifier: MIT
pragma solidity ^0.8.24;

import {AccessControl} from "@openzeppelin/contracts/access/AccessControl.sol";
import {Pausable} from "@openzeppelin/contracts/utils/Pausable.sol";
import {ReentrancyGuard} from "@openzeppelin/contracts/utils/ReentrancyGuard.sol";
import {EIP712} from "@openzeppelin/contracts/utils/cryptography/EIP712.sol";
import {ECDSA} from "@openzeppelin/contracts/utils/cryptography/ECDSA.sol";
import {IInsurancePool} from "./interfaces/IInsurancePool.sol";
import {IFlightOracleRegistry} from "./interfaces/IFlightOracleRegistry.sol";

/// @title PolicyManager
/// @notice Finite-state-machine manager for parametric flight insurance policies with EIP-712 quotes.
contract PolicyManager is AccessControl, Pausable, ReentrancyGuard, EIP712 {
    bytes32 public constant PAUSER_ROLE = keccak256("PAUSER_ROLE");
    bytes32 public constant QUOTE_TYPEHASH = keccak256(
        "Quote(bytes32 flightId,uint96 payout,uint96 premium,uint64 deadline,bytes32 modelHash)"
    );

    enum PolicyState {
        Active,
        Disputed,
        PaidOut,
        Expired
    }

    struct Quote {
        bytes32 flightId;
        uint96 payout;
        uint96 premium;
        uint64 deadline;
        bytes32 modelHash;
    }

    // Tightly packed struct:
    // Slot 0: holder (20B) + payout (12B)
    // Slot 1: premium (12B) + departureTs (8B) + state (1B)
    // Slot 2: flightId (32B)
    // Slot 3: modelHash (32B)
    struct Policy {
        address holder;
        uint96 payout;
        uint96 premium;
        uint64 departureTs;
        PolicyState state;
        bytes32 flightId;
        bytes32 modelHash;
    }

    IInsurancePool public immutable POOL;
    IFlightOracleRegistry public immutable ORACLE_REGISTRY;
    uint64 public immutable MIN_LEAD_TIME;

    address public quoteSigner;
    uint256 public nextPolicyId;

    mapping(uint256 => Policy) public policies;
    mapping(bytes32 => bool) public usedQuotes;

    event PolicyCreated(
        uint256 indexed policyId,
        address indexed holder,
        bytes32 indexed flightId,
        uint96 payout,
        uint96 premium,
        bytes32 modelHash
    );
    event PolicyDisputed(uint256 indexed policyId, bytes32 indexed flightId);
    event PolicySettled(uint256 indexed policyId, PolicyState finalState, uint96 payout);
    event QuoteSignerUpdated(address indexed oldSigner, address indexed newSigner);

    error ZeroAddress();
    error ZeroAmount();
    error QuoteExpired(uint64 deadline, uint256 currentTs);
    error QuoteAlreadyUsed(bytes32 digest);
    error InvalidQuoteParameters();
    error InvalidSignature();
    error ModelNotActive(bytes32 modelHash);
    error DepartureTooSoon(uint64 departureTs, uint256 minAllowed);
    error InvalidPolicyState(PolicyState current);
    error PolicyNotFound(uint256 policyId);
    error FlightNotDisputed(bytes32 flightId);
    error FlightNotFinalized(bytes32 flightId);

    /// @notice Initializes PolicyManager with pool, oracle registry, quote signer, and lead time.
    constructor(
        address admin,
        address pool_,
        address oracleRegistry_,
        address quoteSigner_,
        uint64 minLeadTime_
    ) EIP712("ParametricFlightInsurance", "1") {
        if (admin == address(0) || pool_ == address(0) || oracleRegistry_ == address(0) || quoteSigner_ == address(0)) {
            revert ZeroAddress();
        }
        _grantRole(DEFAULT_ADMIN_ROLE, admin);
        _grantRole(PAUSER_ROLE, admin);
        POOL = IInsurancePool(pool_);
        ORACLE_REGISTRY = IFlightOracleRegistry(oracleRegistry_);
        quoteSigner = quoteSigner_;
        MIN_LEAD_TIME = minLeadTime_;
    }

    /// @notice Purchases a parametric insurance policy using an EIP-712 ML quote signature.
    function buyPolicy(
        bytes32 flightId,
        uint96 payout,
        uint64 departureTs,
        Quote calldata quote,
        bytes calldata signature
    ) external payable nonReentrant whenNotPaused returns (uint256 policyId) {
        if (payout == 0 || quote.premium == 0) revert ZeroAmount();
        if (quote.flightId != flightId || quote.payout != payout || msg.value != quote.premium) {
            revert InvalidQuoteParameters();
        }
        if (block.timestamp > quote.deadline) {
            revert QuoteExpired(quote.deadline, block.timestamp);
        }
        if (departureTs < block.timestamp + MIN_LEAD_TIME) {
            revert DepartureTooSoon(departureTs, block.timestamp + MIN_LEAD_TIME);
        }
        if (!ORACLE_REGISTRY.isModelActive(quote.modelHash)) {
            revert ModelNotActive(quote.modelHash);
        }

        bytes32 digest = hashQuote(quote);
        if (usedQuotes[digest]) revert QuoteAlreadyUsed(digest);

        address recovered = ECDSA.recover(digest, signature);
        if (recovered != quoteSigner) revert InvalidSignature();

        usedQuotes[digest] = true;
        policyId = nextPolicyId++;

        policies[policyId] = Policy({
            holder: msg.sender,
            payout: payout,
            premium: quote.premium,
            departureTs: departureTs,
            state: PolicyState.Active,
            flightId: flightId,
            modelHash: quote.modelHash
        });

        emit PolicyCreated(policyId, msg.sender, flightId, payout, quote.premium, quote.modelHash);

        POOL.receivePremium{value: msg.value}();
        POOL.lockCollateral(payout);
    }

    /// @notice Transitions an Active policy to Disputed when an active dispute exists in FlightOracleRegistry.
    function markDisputed(uint256 policyId) external {
        if (policyId >= nextPolicyId) revert PolicyNotFound(policyId);
        Policy storage p = policies[policyId];
        if (p.state != PolicyState.Active) revert InvalidPolicyState(p.state);

        (,, bool disputed) = ORACLE_REGISTRY.isFlightFinalized(p.flightId);
        if (!disputed) revert FlightNotDisputed(p.flightId);

        p.state = PolicyState.Disputed;
        emit PolicyDisputed(policyId, p.flightId);
    }

    /// @notice Settles an Active or Disputed policy once the oracle outcome is finalized.
    function settlePolicy(uint256 policyId) external nonReentrant {
        if (policyId >= nextPolicyId) revert PolicyNotFound(policyId);
        Policy storage p = policies[policyId];
        if (p.state != PolicyState.Active && p.state != PolicyState.Disputed) {
            revert InvalidPolicyState(p.state);
        }

        (bool finalized, bool delayed,) = ORACLE_REGISTRY.isFlightFinalized(p.flightId);
        if (!finalized) revert FlightNotFinalized(p.flightId);

        if (delayed) {
            p.state = PolicyState.PaidOut;
            emit PolicySettled(policyId, PolicyState.PaidOut, p.payout);
            POOL.creditPayout(p.holder, p.payout);
        } else {
            p.state = PolicyState.Expired;
            emit PolicySettled(policyId, PolicyState.Expired, 0);
            POOL.releaseCollateral(p.payout);
        }
    }

    /// @notice Updates the EIP-712 quote signer address (oracle key rotation).
    function setQuoteSigner(address newSigner) external onlyRole(DEFAULT_ADMIN_ROLE) {
        if (newSigner == address(0)) revert ZeroAddress();
        address old = quoteSigner;
        quoteSigner = newSigner;
        emit QuoteSignerUpdated(old, newSigner);
    }

    /// @notice Pauses new policy purchases.
    function pause() external onlyRole(PAUSER_ROLE) {
        _pause();
    }

    /// @notice Unpauses policy purchases.
    function unpause() external onlyRole(PAUSER_ROLE) {
        _unpause();
    }

    /// @notice Computes the EIP-712 digest for a Quote struct.
    function hashQuote(Quote calldata quote) public view returns (bytes32) {
        return _hashTypedDataV4(
            keccak256(
                abi.encode(
                    QUOTE_TYPEHASH,
                    quote.flightId,
                    quote.payout,
                    quote.premium,
                    quote.deadline,
                    quote.modelHash
                )
            )
        );
    }

    /// @notice Returns a paginated slice of policies to avoid unbounded loops.
    function getPolicies(uint256 offset, uint256 limit) external view returns (Policy[] memory slice) {
        uint256 total = nextPolicyId;
        if (offset >= total) return new Policy[](0);
        uint256 end = offset + limit;
        if (end > total) end = total;
        slice = new Policy[](end - offset);
        for (uint256 i = offset; i < end; ++i) {
            slice[i - offset] = policies[i];
        }
    }
}
