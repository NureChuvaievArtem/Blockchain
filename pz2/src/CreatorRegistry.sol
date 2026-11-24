// SPDX-License-Identifier: MIT
pragma solidity ^0.8.24;

import {AccessControl} from "@openzeppelin/contracts/access/AccessControl.sol";
import {Pausable} from "@openzeppelin/contracts/utils/Pausable.sol";
import {ICreatorRegistry} from "./interfaces/ICreatorRegistry.sol";

/// @title CreatorRegistry
/// @notice Role-based registry for campaign creators with moderation and paginated reads.
contract CreatorRegistry is AccessControl, Pausable, ICreatorRegistry {
    /// @notice Role for moderators who verify or suspend creators.
    bytes32 public constant MODERATOR_ROLE = keccak256("MODERATOR_ROLE");

    /// @notice Role assigned to verified creators permitted to launch campaigns.
    bytes32 public constant CREATOR_ROLE = keccak256("CREATOR_ROLE");

    /// @notice Role assigned to the CrowdfundingPlatform contract to record campaign counts.
    bytes32 public constant PLATFORM_ROLE = keccak256("PLATFORM_ROLE");

    /// @notice Profile metadata for a registered creator.
    struct CreatorProfile {
        address creator;
        uint64 registeredAt;
        uint32 campaignsCreated;
        bool verified;
        bool suspended;
        string name;
        string metadataURI;
    }

    mapping(address => CreatorProfile) private _profiles;
    address[] private _creatorAddresses;

    /// @notice Emitted when a user applies for creator registration.
    event CreatorApplied(address indexed creator, string name, string metadataURI);

    /// @notice Emitted when a moderator verifies a creator.
    event CreatorVerified(address indexed creator, address indexed moderator);

    /// @notice Emitted when a moderator suspends or unsuspends a creator.
    event CreatorSuspensionChanged(address indexed creator, bool suspended, address indexed moderator);

    /// @notice Emitted when a creator's campaign count is incremented.
    event CreatorCampaignRecorded(address indexed creator, uint32 totalCampaigns);

    error ZeroAddress();
    error EmptyName();
    error AlreadyRegistered();
    error CreatorNotRegistered();
    error CreatorSuspended();
    error InvalidPaginationLimit();

    /// @notice Initializes the registry and grants admin and moderator roles to admin.
    /// @param admin Address receiving DEFAULT_ADMIN_ROLE and initial MODERATOR_ROLE.
    constructor(address admin) {
        if (admin == address(0)) revert ZeroAddress();
        _grantRole(DEFAULT_ADMIN_ROLE, admin);
        _grantRole(MODERATOR_ROLE, admin);
    }

    /// @notice Submits a creator profile for verification.
    /// @param name Display name of the creator or organization.
    /// @param metadataURI Off-chain metadata link (e.g. IPFS CID or profile URL).
    function applyAsCreator(string calldata name, string calldata metadataURI) external whenNotPaused {
        if (bytes(name).length == 0) revert EmptyName();
        if (_profiles[msg.sender].registeredAt != 0) revert AlreadyRegistered();

        _profiles[msg.sender] = CreatorProfile({
            creator: msg.sender,
            registeredAt: uint64(block.timestamp),
            campaignsCreated: 0,
            verified: false,
            suspended: false,
            name: name,
            metadataURI: metadataURI
        });
        _creatorAddresses.push(msg.sender);

        emit CreatorApplied(msg.sender, name, metadataURI);
    }

    /// @notice Approves a registered creator and grants CREATOR_ROLE.
    /// @param creator Address of the creator to verify.
    function verifyCreator(address creator) external onlyRole(MODERATOR_ROLE) whenNotPaused {
        CreatorProfile storage profile = _profiles[creator];
        if (profile.registeredAt == 0) revert CreatorNotRegistered();
        if (profile.suspended) revert CreatorSuspended();

        profile.verified = true;
        _grantRole(CREATOR_ROLE, creator);

        emit CreatorVerified(creator, msg.sender);
    }

    /// @notice Suspends or reinstates a creator.
    /// @param creator Address of the creator.
    /// @param suspended True to suspend, false to reinstate.
    function setSuspended(address creator, bool suspended) external onlyRole(MODERATOR_ROLE) {
        CreatorProfile storage profile = _profiles[creator];
        if (profile.registeredAt == 0) revert CreatorNotRegistered();

        profile.suspended = suspended;
        if (suspended) {
            _revokeRole(CREATOR_ROLE, creator);
        } else if (profile.verified) {
            _grantRole(CREATOR_ROLE, creator);
        }

        emit CreatorSuspensionChanged(creator, suspended, msg.sender);
    }

    /// @inheritdoc ICreatorRegistry
    function isVerifiedCreator(address account) external view override returns (bool) {
        CreatorProfile storage profile = _profiles[account];
        return profile.verified && !profile.suspended && hasRole(CREATOR_ROLE, account);
    }

    /// @inheritdoc ICreatorRegistry
    function recordCampaignCreated(address creator) external override onlyRole(PLATFORM_ROLE) {
        CreatorProfile storage profile = _profiles[creator];
        if (profile.registeredAt == 0) revert CreatorNotRegistered();
        unchecked {
            profile.campaignsCreated += 1;
        }
        emit CreatorCampaignRecorded(creator, profile.campaignsCreated);
    }

    /// @notice Returns a single creator profile.
    /// @param creator Address of the creator.
    function getCreator(address creator) external view returns (CreatorProfile memory) {
        if (_profiles[creator].registeredAt == 0) revert CreatorNotRegistered();
        return _profiles[creator];
    }

    /// @notice Returns a paginated slice of registered creators.
    /// @param offset Starting index.
    /// @param limit Maximum number of records to return (1..50).
    function getCreators(
        uint256 offset,
        uint256 limit
    ) external view returns (CreatorProfile[] memory page, uint256 total) {
        if (limit == 0 || limit > 50) revert InvalidPaginationLimit();
        total = _creatorAddresses.length;
        if (offset >= total) {
            return (new CreatorProfile[](0), total);
        }
        uint256 end = offset + limit;
        if (end > total) {
            end = total;
        }
        uint256 count = end - offset;
        page = new CreatorProfile[](count);
        for (uint256 i = 0; i < count; ) {
            page[i] = _profiles[_creatorAddresses[offset + i]];
            unchecked {
                ++i;
            }
        }
    }

    /// @notice Pauses creator applications and verifications.
    function pause() external onlyRole(DEFAULT_ADMIN_ROLE) {
        _pause();
    }

    /// @notice Unpauses creator applications and verifications.
    function unpause() external onlyRole(DEFAULT_ADMIN_ROLE) {
        _unpause();
    }
}
