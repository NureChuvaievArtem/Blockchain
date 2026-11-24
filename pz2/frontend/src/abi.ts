import { Interface } from "ethers";

export const PLATFORM_ABI = [
  "function CREATOR_REGISTRY() view returns (address)",
  "function REWARD_TOKEN() view returns (address)",
  "function REWARD_RATE() view returns (uint256)",
  "function platformFeeBps() view returns (uint16)",
  "function campaignCount() view returns (uint256)",
  "function accumulatedFees() view returns (uint256)",
  "function paused() view returns (bool)",
  "function contributions(uint256, address) view returns (uint256)",
  "function rewardClaimed(uint256, address) view returns (bool)",
  "function createCampaign(string title, uint96 goal, uint64 durationSeconds) returns (uint256)",
  "function contribute(uint256 campaignId) payable",
  "function cancelCampaign(uint256 campaignId)",
  "function claimCreatorFunds(uint256 campaignId)",
  "function claimRefund(uint256 campaignId)",
  "function claimRewards(uint256 campaignId)",
  "function withdrawPlatformFees()",
  "function getCampaigns(uint256 offset, uint256 limit) view returns (tuple(uint256 id, address creator, uint96 goal, uint64 deadline, uint96 raised, bool withdrawn, bool cancelled, uint8 state, string title)[] page, uint256 total)",
  "event CampaignCreated(uint256 indexed campaignId, address indexed creator, string title, uint96 goal, uint64 deadline)",
  "event Contributed(uint256 indexed campaignId, address indexed backer, uint256 amount, uint96 totalRaised)",
  "event CreatorFundsClaimed(uint256 indexed campaignId, address indexed creator, uint256 payout, uint256 fee)",
  "event RefundClaimed(uint256 indexed campaignId, address indexed backer, uint256 amount)",
  "event RewardsClaimed(uint256 indexed campaignId, address indexed backer, uint256 tokenAmount)",
  "event CampaignCancelled(uint256 indexed campaignId, address indexed by)",
  "error NotVerifiedCreator()",
  "error EmptyTitle()",
  "error InvalidGoal()",
  "error InvalidDuration()",
  "error CampaignNotFound()",
  "error CampaignNotActive()",
  "error ZeroContribution()",
  "error GoalOverflow()",
  "error DeadlineNotReached()",
  "error GoalNotReached()",
  "error AlreadyWithdrawn()",
  "error NotCampaignCreator()",
  "error RefundNotAvailable()",
  "error NothingToRefund()",
  "error RewardsNotAvailable()",
  "error RewardsAlreadyClaimed()",
  "error NoFeesToWithdraw()",
  "error EnforcedPause()",
];

export const REGISTRY_ABI = [
  "function applyAsCreator(string name, string metadataURI)",
  "function verifyCreator(address creator)",
  "function isVerifiedCreator(address account) view returns (bool)",
  "function hasRole(bytes32 role, address account) view returns (bool)",
  "function MODERATOR_ROLE() view returns (bytes32)",
  "function getCreators(uint256 offset, uint256 limit) view returns (tuple(address creator, uint64 registeredAt, uint32 campaignsCreated, bool verified, bool suspended, string name, string metadataURI)[] page, uint256 total)",
  "event CreatorApplied(address indexed creator, string name, string metadataURI)",
  "event CreatorVerified(address indexed creator, address indexed moderator)",
  "error EmptyName()",
  "error AlreadyRegistered()",
  "error CreatorNotRegistered()",
  "error CreatorSuspended()",
  "error AccessControlUnauthorizedAccount(address account, bytes32 neededRole)",
];

export const TOKEN_ABI = [
  "function balanceOf(address account) view returns (uint256)",
  "function symbol() view returns (string)",
];

const ERROR_MESSAGES: Record<string, string> = {
  NotVerifiedCreator: "Your wallet is not a verified creator yet. Apply and get verified in the Creator Registry first.",
  EmptyTitle: "Campaign title cannot be empty.",
  InvalidGoal: "Campaign goal must be greater than 0 ETH.",
  InvalidDuration: "Campaign duration must be at least 60 seconds.",
  CampaignNotFound: "Campaign ID does not exist.",
  CampaignNotActive: "This campaign is closed or cancelled.",
  ZeroContribution: "Contribution amount must be greater than 0 ETH.",
  DeadlineNotReached: "Cannot claim creator funds before the campaign deadline.",
  GoalNotReached: "Campaign did not reach its funding goal.",
  AlreadyWithdrawn: "Creator funds have already been withdrawn.",
  NotCampaignCreator: "Only the campaign creator (or admin) can perform this action.",
  RefundNotAvailable: "Refunds are only available if the campaign failed after its deadline or was cancelled.",
  NothingToRefund: "You have no refundable contribution in this campaign.",
  RewardsNotAvailable: "Rewards can only be claimed by backers after a successful campaign ends.",
  RewardsAlreadyClaimed: "You have already claimed your CFW reward tokens for this campaign.",
  NoFeesToWithdraw: "There are no accumulated platform fees to withdraw.",
  EnforcedPause: "The platform is currently paused by the administrator.",
  EmptyName: "Creator name cannot be empty.",
  AlreadyRegistered: "This wallet has already applied in the Creator Registry.",
  CreatorNotRegistered: "Creator address is not registered.",
  CreatorSuspended: "This creator account is currently suspended.",
  AccessControlUnauthorizedAccount: "Your connected account lacks the required role for this action.",
};

const combinedInterface = new Interface([...PLATFORM_ABI, ...REGISTRY_ABI]);

export function decodeContractError(err: unknown): string {
  const e = err as { code?: string; data?: string; info?: { error?: { data?: string } }; shortMessage?: string; message?: string };
  if (e?.code === "ACTION_REJECTED") {
    return "Transaction rejected in MetaMask.";
  }
  const rawData = e?.data || e?.info?.error?.data;
  if (typeof rawData === "string" && rawData.startsWith("0x")) {
    try {
      const parsed = combinedInterface.parseError(rawData);
      if (parsed && ERROR_MESSAGES[parsed.name]) {
        return ERROR_MESSAGES[parsed.name];
      }
      if (parsed) {
        return `Contract reverted: ${parsed.name}`;
      }
    } catch {
      // fall through
    }
  }
  return e?.shortMessage || e?.message || "Transaction failed.";
}
