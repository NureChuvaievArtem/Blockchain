// SPDX-License-Identifier: MIT
pragma solidity ^0.8.24;

import {AccessControl} from "@openzeppelin/contracts/access/AccessControl.sol";
import {Pausable} from "@openzeppelin/contracts/utils/Pausable.sol";
import {ReentrancyGuard} from "@openzeppelin/contracts/utils/ReentrancyGuard.sol";
import {ICreatorRegistry} from "./interfaces/ICreatorRegistry.sol";
import {IRewardToken} from "./interfaces/IRewardToken.sol";

/// @title CrowdfundingPlatform
/// @notice Milestone/deadline-based crowdfunding platform with pull-payment refunds, ERC-20 rewards, and role checks.
contract CrowdfundingPlatform is AccessControl, Pausable, ReentrancyGuard {
    /// @notice Role allowed to pause/unpause critical functions in emergencies.
    bytes32 public constant PAUSER_ROLE = keccak256("PAUSER_ROLE");

    /// @notice Maximum platform fee in basis points (10% = 1000 bps).
    uint16 public constant MAX_FEE_BPS = 1000;

    /// @notice Minimum campaign duration (1 minute) to prevent instant-expiry edge cases.
    uint64 public constant MIN_DURATION = 60;

    /// @notice Lifecycle states of a campaign.
    enum CampaignState {
        Active,
        Successful,
        Failed,
        PaidOut,
        Cancelled
    }

    /// @notice Packed storage layout for campaign data (2 slots for fixed fields + title).
    struct Campaign {
        address creator;
        uint96 goal;
        uint64 deadline;
        uint96 raised;
        bool withdrawn;
        bool cancelled;
        string title;
    }

    /// @notice Read-only view struct including campaign ID and derived state.
    struct CampaignView {
        uint256 id;
        address creator;
        uint96 goal;
        uint64 deadline;
        uint96 raised;
        bool withdrawn;
        bool cancelled;
        CampaignState state;
        string title;
    }

    ICreatorRegistry public immutable CREATOR_REGISTRY;
    IRewardToken public immutable REWARD_TOKEN;
    uint256 public immutable REWARD_RATE;

    uint16 public platformFeeBps;
    uint256 public campaignCount;
    uint256 public accumulatedFees;
    uint256 public totalLockedEth;

    mapping(uint256 => Campaign) private _campaigns;
    mapping(uint256 => mapping(address => uint256)) public contributions;
    mapping(uint256 => mapping(address => bool)) public rewardClaimed;

    event CampaignCreated(
        uint256 indexed campaignId,
        address indexed creator,
        string title,
        uint96 goal,
        uint64 deadline
    );
    event Contributed(uint256 indexed campaignId, address indexed backer, uint256 amount, uint96 totalRaised);
    event CreatorFundsClaimed(uint256 indexed campaignId, address indexed creator, uint256 payout, uint256 fee);
    event RefundClaimed(uint256 indexed campaignId, address indexed backer, uint256 amount);
    event RewardsClaimed(uint256 indexed campaignId, address indexed backer, uint256 tokenAmount);
    event CampaignCancelled(uint256 indexed campaignId, address indexed by);
    event PlatformFeesWithdrawn(address indexed to, uint256 amount);
    event PlatformFeeUpdated(uint16 newFeeBps);

    error ZeroAddress();
    error FeeTooHigh();
    error NotVerifiedCreator();
    error EmptyTitle();
    error InvalidGoal();
    error InvalidDuration();
    error CampaignNotFound();
    error CampaignNotActive();
    error ZeroContribution();
    error GoalOverflow();
    error DeadlineNotReached();
    error GoalNotReached();
    error AlreadyWithdrawn();
    error NotCampaignCreator();
    error RefundNotAvailable();
    error NothingToRefund();
    error RewardsNotAvailable();
    error RewardsAlreadyClaimed();
    error NoFeesToWithdraw();
    error TransferFailed();
    error InvalidPaginationLimit();

    /// @notice Initializes the crowdfunding platform.
    /// @param admin Address receiving DEFAULT_ADMIN_ROLE and PAUSER_ROLE.
    /// @param creatorRegistry Address of CreatorRegistry contract.
    /// @param rewardToken Address of RewardToken contract.
    /// @param initialFeeBps Initial platform fee in basis points (e.g., 250 = 2.5%).
    /// @param initialRewardRate Reward tokens minted per 1 wei contributed.
    constructor(
        address admin,
        address creatorRegistry,
        address rewardToken,
        uint16 initialFeeBps,
        uint256 initialRewardRate
    ) {
        if (admin == address(0) || creatorRegistry == address(0) || rewardToken == address(0)) {
            revert ZeroAddress();
        }
        if (initialFeeBps > MAX_FEE_BPS) revert FeeTooHigh();

        _grantRole(DEFAULT_ADMIN_ROLE, admin);
        _grantRole(PAUSER_ROLE, admin);

        CREATOR_REGISTRY = ICreatorRegistry(creatorRegistry);
        REWARD_TOKEN = IRewardToken(rewardToken);
        REWARD_RATE = initialRewardRate;
        platformFeeBps = initialFeeBps;
    }

    /// @notice Creates a new crowdfunding campaign. Caller must be a verified creator.
    /// @param title Human-readable campaign title.
    /// @param goal Funding target in wei.
    /// @param durationSeconds Duration from now until deadline in seconds.
    /// @return campaignId Newly assigned campaign ID.
    function createCampaign(
        string calldata title,
        uint96 goal,
        uint64 durationSeconds
    ) external whenNotPaused returns (uint256 campaignId) {
        if (!CREATOR_REGISTRY.isVerifiedCreator(msg.sender)) revert NotVerifiedCreator();
        if (bytes(title).length == 0) revert EmptyTitle();
        if (goal == 0) revert InvalidGoal();
        if (durationSeconds < MIN_DURATION) revert InvalidDuration();

        campaignId = campaignCount;
        unchecked {
            campaignCount = campaignId + 1;
        }

        uint64 deadline = uint64(block.timestamp) + durationSeconds;
        _campaigns[campaignId] = Campaign({
            creator: msg.sender,
            goal: goal,
            deadline: deadline,
            raised: 0,
            withdrawn: false,
            cancelled: false,
            title: title
        });

        emit CampaignCreated(campaignId, msg.sender, title, goal, deadline);
        CREATOR_REGISTRY.recordCampaignCreated(msg.sender);
    }

    /// @notice Contributes ETH to an active campaign before its deadline.
    /// @param campaignId Target campaign ID.
    function contribute(uint256 campaignId) external payable whenNotPaused {
        if (campaignId >= campaignCount) revert CampaignNotFound();
        Campaign storage c = _campaigns[campaignId];
        if (c.cancelled || block.timestamp >= c.deadline) revert CampaignNotActive();
        if (msg.value == 0) revert ZeroContribution();
        if (uint256(c.raised) + msg.value > type(uint96).max) revert GoalOverflow();

        c.raised += uint96(msg.value);
        contributions[campaignId][msg.sender] += msg.value;
        totalLockedEth += msg.value;

        emit Contributed(campaignId, msg.sender, msg.value, c.raised);
    }

    /// @notice Cancels an active campaign (only creator or admin, before withdrawal).
    /// @param campaignId Target campaign ID.
    function cancelCampaign(uint256 campaignId) external {
        if (campaignId >= campaignCount) revert CampaignNotFound();
        Campaign storage c = _campaigns[campaignId];
        if (msg.sender != c.creator && !hasRole(DEFAULT_ADMIN_ROLE, msg.sender)) {
            revert NotCampaignCreator();
        }
        if (c.cancelled) revert CampaignNotActive();
        if (c.withdrawn) revert AlreadyWithdrawn();

        c.cancelled = true;
        emit CampaignCancelled(campaignId, msg.sender);
    }

    /// @notice Allows the creator to pull raised funds (minus platform fee) after a successful campaign.
    /// @param campaignId Target campaign ID.
    function claimCreatorFunds(uint256 campaignId) external nonReentrant whenNotPaused {
        if (campaignId >= campaignCount) revert CampaignNotFound();
        Campaign storage c = _campaigns[campaignId];
        if (msg.sender != c.creator) revert NotCampaignCreator();
        if (c.cancelled) revert CampaignNotActive();
        if (block.timestamp < c.deadline) revert DeadlineNotReached();
        if (c.raised < c.goal) revert GoalNotReached();
        if (c.withdrawn) revert AlreadyWithdrawn();

        // Effects before interaction (CEI)
        c.withdrawn = true;
        uint256 raisedAmount = uint256(c.raised);
        uint256 fee = (raisedAmount * platformFeeBps) / 10_000;
        uint256 payout = raisedAmount - fee;
        accumulatedFees += fee;
        totalLockedEth -= payout;

        emit CreatorFundsClaimed(campaignId, msg.sender, payout, fee);

        (bool ok, ) = payable(msg.sender).call{value: payout}("");
        if (!ok) revert TransferFailed();
    }

    /// @notice Pull-payment refund for backers when a campaign fails or is cancelled.
    /// @param campaignId Target campaign ID.
    function claimRefund(uint256 campaignId) external nonReentrant {
        if (campaignId >= campaignCount) revert CampaignNotFound();
        Campaign storage c = _campaigns[campaignId];

        bool failedAfterDeadline = block.timestamp >= c.deadline && c.raised < c.goal;
        if (!c.cancelled && !failedAfterDeadline) revert RefundNotAvailable();

        uint256 amount = contributions[campaignId][msg.sender];
        if (amount == 0) revert NothingToRefund();

        // Effects before interaction (CEI)
        contributions[campaignId][msg.sender] = 0;
        totalLockedEth -= amount;

        emit RefundClaimed(campaignId, msg.sender, amount);

        (bool ok, ) = payable(msg.sender).call{value: amount}("");
        if (!ok) revert TransferFailed();
    }

    /// @notice Mints ERC-20 reward tokens to a backer of a successful campaign.
    /// @param campaignId Target campaign ID.
    function claimRewards(uint256 campaignId) external nonReentrant whenNotPaused {
        if (campaignId >= campaignCount) revert CampaignNotFound();
        Campaign storage c = _campaigns[campaignId];
        if (c.cancelled || block.timestamp < c.deadline || c.raised < c.goal) {
            revert RewardsNotAvailable();
        }
        uint256 contributed = contributions[campaignId][msg.sender];
        if (contributed == 0) revert RewardsNotAvailable();
        if (rewardClaimed[campaignId][msg.sender]) revert RewardsAlreadyClaimed();

        rewardClaimed[campaignId][msg.sender] = true;
        uint256 tokens = contributed * REWARD_RATE;

        emit RewardsClaimed(campaignId, msg.sender, tokens);
        REWARD_TOKEN.mint(msg.sender, tokens);
    }

    /// @notice Withdraws accumulated platform fees to admin.
    function withdrawPlatformFees() external nonReentrant onlyRole(DEFAULT_ADMIN_ROLE) {
        uint256 amount = accumulatedFees;
        if (amount == 0) revert NoFeesToWithdraw();

        accumulatedFees = 0;
        totalLockedEth -= amount;

        emit PlatformFeesWithdrawn(msg.sender, amount);

        (bool ok, ) = payable(msg.sender).call{value: amount}("");
        if (!ok) revert TransferFailed();
    }

    /// @notice Updates the platform fee in basis points.
    /// @param newFeeBps New fee (<= MAX_FEE_BPS).
    function setPlatformFeeBps(uint16 newFeeBps) external onlyRole(DEFAULT_ADMIN_ROLE) {
        if (newFeeBps > MAX_FEE_BPS) revert FeeTooHigh();
        platformFeeBps = newFeeBps;
        emit PlatformFeeUpdated(newFeeBps);
    }

    /// @notice Pauses campaign creation, contributions, and creator/reward claims.
    function pause() external onlyRole(PAUSER_ROLE) {
        _pause();
    }

    /// @notice Resumes paused operations.
    function unpause() external onlyRole(PAUSER_ROLE) {
        _unpause();
    }

    /// @notice Computes the current lifecycle state of a campaign.
    /// @param campaignId Target campaign ID.
    function getCampaignState(uint256 campaignId) public view returns (CampaignState) {
        if (campaignId >= campaignCount) revert CampaignNotFound();
        Campaign storage c = _campaigns[campaignId];
        if (c.cancelled) return CampaignState.Cancelled;
        if (c.withdrawn) return CampaignState.PaidOut;
        if (block.timestamp < c.deadline) return CampaignState.Active;
        if (c.raised >= c.goal) return CampaignState.Successful;
        return CampaignState.Failed;
    }

    /// @notice Returns a single campaign with its derived state.
    /// @param campaignId Target campaign ID.
    function getCampaign(uint256 campaignId) external view returns (CampaignView memory) {
        if (campaignId >= campaignCount) revert CampaignNotFound();
        Campaign storage c = _campaigns[campaignId];
        return CampaignView({
            id: campaignId,
            creator: c.creator,
            goal: c.goal,
            deadline: c.deadline,
            raised: c.raised,
            withdrawn: c.withdrawn,
            cancelled: c.cancelled,
            state: getCampaignState(campaignId),
            title: c.title
        });
    }

    /// @notice Returns a paginated slice of campaigns.
    /// @param offset Starting index.
    /// @param limit Maximum number of campaigns to return (1..50).
    function getCampaigns(
        uint256 offset,
        uint256 limit
    ) external view returns (CampaignView[] memory page, uint256 total) {
        if (limit == 0 || limit > 50) revert InvalidPaginationLimit();
        total = campaignCount;
        if (offset >= total) {
            return (new CampaignView[](0), total);
        }
        uint256 end = offset + limit;
        if (end > total) {
            end = total;
        }
        uint256 count = end - offset;
        page = new CampaignView[](count);
        for (uint256 i = 0; i < count; ) {
            uint256 id = offset + i;
            Campaign storage c = _campaigns[id];
            page[i] = CampaignView({
                id: id,
                creator: c.creator,
                goal: c.goal,
                deadline: c.deadline,
                raised: c.raised,
                withdrawn: c.withdrawn,
                cancelled: c.cancelled,
                state: getCampaignState(id),
                title: c.title
            });
            unchecked {
                ++i;
            }
        }
    }
}
