// SPDX-License-Identifier: MIT
pragma solidity ^0.8.24;

import {Test} from "forge-std/Test.sol";
import {IAccessControl} from "@openzeppelin/contracts/access/IAccessControl.sol";
import {Pausable} from "@openzeppelin/contracts/utils/Pausable.sol";
import {RewardToken} from "../src/RewardToken.sol";
import {CreatorRegistry} from "../src/CreatorRegistry.sol";
import {CrowdfundingPlatform} from "../src/CrowdfundingPlatform.sol";
import {VulnerableCrowdfunding} from "../src/security/VulnerableCrowdfunding.sol";
import {ReentrancyAttacker} from "../src/security/ReentrancyAttacker.sol";

contract CrowdfundingTest is Test {
    RewardToken internal token;
    CreatorRegistry internal registry;
    CrowdfundingPlatform internal platform;

    address internal admin = makeAddr("admin");
    address internal moderator = makeAddr("moderator");
    address internal creator = makeAddr("creator");
    address internal creator2 = makeAddr("creator2");
    address internal backer1 = makeAddr("backer1");
    address internal backer2 = makeAddr("backer2");
    address internal stranger = makeAddr("stranger");

    uint16 internal constant FEE_BPS = 250; // 2.5%
    uint256 internal constant REWARD_RATE = 100;
    uint96 internal constant GOAL = 5 ether;
    uint64 internal constant DURATION = 7 days;

    function setUp() public {
        vm.startPrank(admin);
        token = new RewardToken(admin);
        registry = new CreatorRegistry(admin);
        platform = new CrowdfundingPlatform(
            admin,
            address(registry),
            address(token),
            FEE_BPS,
            REWARD_RATE
        );

        token.grantRole(token.MINTER_ROLE(), address(platform));
        registry.grantRole(registry.PLATFORM_ROLE(), address(platform));
        registry.grantRole(registry.MODERATOR_ROLE(), moderator);
        vm.stopPrank();

        vm.deal(backer1, 20 ether);
        vm.deal(backer2, 20 ether);
        vm.deal(stranger, 20 ether);
    }

    function _registerAndVerify(address user, string memory name) internal {
        vm.prank(user);
        registry.applyAsCreator(name, "ipfs://creator-meta");
        vm.prank(moderator);
        registry.verifyCreator(user);
    }

    function _createDefaultCampaign() internal returns (uint256) {
        _registerAndVerify(creator, "Alice Studio");
        vm.prank(creator);
        return platform.createCampaign("Solar Sensor Kit", GOAL, DURATION);
    }

    // --- 1. Deployment & Roles ---

    function test_ConstructorRevertsOnZeroAddressAndHighFee() public {
        vm.expectRevert(CrowdfundingPlatform.ZeroAddress.selector);
        new CrowdfundingPlatform(address(0), address(registry), address(token), FEE_BPS, REWARD_RATE);

        vm.expectRevert(CrowdfundingPlatform.FeeTooHigh.selector);
        new CrowdfundingPlatform(admin, address(registry), address(token), 1001, REWARD_RATE);
    }

    function test_CreatorRegistrationAndVerificationFlow() public {
        vm.prank(creator);
        registry.applyAsCreator("Alice", "ipfs://a");
        assertFalse(registry.isVerifiedCreator(creator));

        vm.prank(moderator);
        registry.verifyCreator(creator);
        assertTrue(registry.isVerifiedCreator(creator));

        CreatorRegistry.CreatorProfile memory p = registry.getCreator(creator);
        assertEq(p.name, "Alice");
        assertTrue(p.verified);
    }

    function test_CreatorRegistryRevertsOnInvalidInputs() public {
        vm.prank(creator);
        vm.expectRevert(CreatorRegistry.EmptyName.selector);
        registry.applyAsCreator("", "ipfs://a");

        vm.prank(creator);
        registry.applyAsCreator("Alice", "ipfs://a");

        vm.prank(creator);
        vm.expectRevert(CreatorRegistry.AlreadyRegistered.selector);
        registry.applyAsCreator("Alice2", "ipfs://b");

        vm.prank(stranger);
        vm.expectRevert();
        registry.verifyCreator(creator);
    }

    function test_SuspendAndReinstateCreator() public {
        _registerAndVerify(creator, "Alice");
        vm.prank(moderator);
        registry.setSuspended(creator, true);
        assertFalse(registry.isVerifiedCreator(creator));

        vm.prank(creator);
        vm.expectRevert(CrowdfundingPlatform.NotVerifiedCreator.selector);
        platform.createCampaign("Blocked", GOAL, DURATION);

        vm.prank(moderator);
        registry.setSuspended(creator, false);
        assertTrue(registry.isVerifiedCreator(creator));
    }

    function test_RegistryPagination() public {
        _registerAndVerify(creator, "Alice");
        _registerAndVerify(creator2, "Bob");

        (CreatorRegistry.CreatorProfile[] memory page1, uint256 total) = registry.getCreators(0, 1);
        assertEq(total, 2);
        assertEq(page1.length, 1);
        assertEq(page1[0].creator, creator);

        (CreatorRegistry.CreatorProfile[] memory emptyPage, ) = registry.getCreators(5, 10);
        assertEq(emptyPage.length, 0);

        vm.expectRevert(CreatorRegistry.InvalidPaginationLimit.selector);
        registry.getCreators(0, 0);
    }

    // --- 2. Campaign Creation & Contributions ---

    function test_CreateCampaignEmitsEventAndUpdatesRegistry() public {
        _registerAndVerify(creator, "Alice");
        vm.prank(creator);
        vm.expectEmit(true, true, false, true);
        emit CrowdfundingPlatform.CampaignCreated(
            0,
            creator,
            "Open Hardware",
            GOAL,
            uint64(block.timestamp) + DURATION
        );
        uint256 id = platform.createCampaign("Open Hardware", GOAL, DURATION);
        assertEq(id, 0);
        assertEq(registry.getCreator(creator).campaignsCreated, 1);
    }

    function test_CreateCampaignRevertsOnInvalidParams() public {
        vm.prank(stranger);
        vm.expectRevert(CrowdfundingPlatform.NotVerifiedCreator.selector);
        platform.createCampaign("Unverified", GOAL, DURATION);

        _registerAndVerify(creator, "Alice");
        vm.startPrank(creator);

        vm.expectRevert(CrowdfundingPlatform.EmptyTitle.selector);
        platform.createCampaign("", GOAL, DURATION);

        vm.expectRevert(CrowdfundingPlatform.InvalidGoal.selector);
        platform.createCampaign("Zero Goal", 0, DURATION);

        vm.expectRevert(CrowdfundingPlatform.InvalidDuration.selector);
        platform.createCampaign("Short", GOAL, 59);
        vm.stopPrank();
    }

    function test_ContributeBeforeAndAfterDeadlineBoundary() public {
        uint256 id = _createDefaultCampaign();
        uint64 deadline = platform.getCampaign(id).deadline;

        // 1 second before deadline succeeds
        vm.warp(deadline - 1);
        vm.prank(backer1);
        platform.contribute{value: 2 ether}(id);
        assertEq(platform.contributions(id, backer1), 2 ether);

        // At exact deadline fails
        vm.warp(deadline);
        vm.prank(backer2);
        vm.expectRevert(CrowdfundingPlatform.CampaignNotActive.selector);
        platform.contribute{value: 1 ether}(id);
    }

    function test_ContributeRevertsOnZeroAmountAndMissingCampaign() public {
        uint256 id = _createDefaultCampaign();

        vm.prank(backer1);
        vm.expectRevert(CrowdfundingPlatform.ZeroContribution.selector);
        platform.contribute{value: 0}(id);

        vm.prank(backer1);
        vm.expectRevert(CrowdfundingPlatform.CampaignNotFound.selector);
        platform.contribute{value: 1 ether}(999);
    }

    // --- 3. Successful Campaign, Creator Payout, Fees & ERC-20 Rewards ---

    function test_SuccessfulCampaignPayoutAndFeeWithdrawal() public {
        uint256 id = _createDefaultCampaign();
        uint64 deadline = platform.getCampaign(id).deadline;

        vm.prank(backer1);
        platform.contribute{value: 3 ether}(id);
        vm.prank(backer2);
        platform.contribute{value: 3 ether}(id); // Total 6 ETH >= 5 ETH goal

        vm.warp(deadline + 1);
        assertEq(uint256(platform.getCampaignState(id)), uint256(CrowdfundingPlatform.CampaignState.Successful));

        uint256 creatorBalBefore = creator.balance;
        vm.prank(creator);
        platform.claimCreatorFunds(id);

        uint256 expectedFee = (uint256(6 ether) * uint256(FEE_BPS)) / 10_000; // 0.15 ETH
        uint256 expectedPayout = 6 ether - expectedFee;
        assertEq(creator.balance - creatorBalBefore, expectedPayout);
        assertEq(platform.accumulatedFees(), expectedFee);
        assertEq(uint256(platform.getCampaignState(id)), uint256(CrowdfundingPlatform.CampaignState.PaidOut));

        // Double claim fails
        vm.prank(creator);
        vm.expectRevert(CrowdfundingPlatform.AlreadyWithdrawn.selector);
        platform.claimCreatorFunds(id);

        // Admin withdraws fees
        uint256 adminBefore = admin.balance;
        vm.prank(admin);
        platform.withdrawPlatformFees();
        assertEq(admin.balance - adminBefore, expectedFee);
    }

    function test_ClaimCreatorFundsRevertsBeforeDeadlineOrUnderGoalOrWrongCaller() public {
        uint256 id = _createDefaultCampaign();
        uint64 deadline = platform.getCampaign(id).deadline;

        vm.prank(backer1);
        platform.contribute{value: 2 ether}(id);

        vm.prank(creator);
        vm.expectRevert(CrowdfundingPlatform.DeadlineNotReached.selector);
        platform.claimCreatorFunds(id);

        vm.warp(deadline + 1);
        vm.prank(creator);
        vm.expectRevert(CrowdfundingPlatform.GoalNotReached.selector);
        platform.claimCreatorFunds(id);

        vm.prank(stranger);
        vm.expectRevert(CrowdfundingPlatform.NotCampaignCreator.selector);
        platform.claimCreatorFunds(id);
    }

    function test_ClaimRewardsMintsERC20TokensOnce() public {
        uint256 id = _createDefaultCampaign();
        uint64 deadline = platform.getCampaign(id).deadline;

        vm.prank(backer1);
        platform.contribute{value: 5 ether}(id);

        // Cannot claim before deadline
        vm.prank(backer1);
        vm.expectRevert(CrowdfundingPlatform.RewardsNotAvailable.selector);
        platform.claimRewards(id);

        vm.warp(deadline + 1);
        vm.prank(backer1);
        platform.claimRewards(id);
        assertEq(token.balanceOf(backer1), 5 ether * REWARD_RATE);

        // Cannot claim twice
        vm.prank(backer1);
        vm.expectRevert(CrowdfundingPlatform.RewardsAlreadyClaimed.selector);
        platform.claimRewards(id);

        // Non-contributor cannot claim
        vm.prank(stranger);
        vm.expectRevert(CrowdfundingPlatform.RewardsNotAvailable.selector);
        platform.claimRewards(id);
    }

    // --- 4. Failed & Cancelled Campaigns + Pull-Payment Refunds ---

    function test_FailedCampaignPullRefund() public {
        uint256 id = _createDefaultCampaign();
        uint64 deadline = platform.getCampaign(id).deadline;

        vm.prank(backer1);
        platform.contribute{value: 2 ether}(id);

        // Cannot refund before deadline while active
        vm.prank(backer1);
        vm.expectRevert(CrowdfundingPlatform.RefundNotAvailable.selector);
        platform.claimRefund(id);

        vm.warp(deadline + 1);
        assertEq(uint256(platform.getCampaignState(id)), uint256(CrowdfundingPlatform.CampaignState.Failed));

        uint256 balBefore = backer1.balance;
        vm.prank(backer1);
        platform.claimRefund(id);
        assertEq(backer1.balance - balBefore, 2 ether);

        // Second refund reverts
        vm.prank(backer1);
        vm.expectRevert(CrowdfundingPlatform.NothingToRefund.selector);
        platform.claimRefund(id);
    }

    function test_CancelledCampaignAllowsImmediateRefund() public {
        uint256 id = _createDefaultCampaign();
        vm.prank(backer1);
        platform.contribute{value: 2 ether}(id);

        vm.prank(stranger);
        vm.expectRevert(CrowdfundingPlatform.NotCampaignCreator.selector);
        platform.cancelCampaign(id);

        vm.prank(creator);
        platform.cancelCampaign(id);
        assertEq(uint256(platform.getCampaignState(id)), uint256(CrowdfundingPlatform.CampaignState.Cancelled));

        uint256 balBefore = backer1.balance;
        vm.prank(backer1);
        platform.claimRefund(id);
        assertEq(backer1.balance - balBefore, 2 ether);
    }

    // --- 5. Pagination & Emergency Pause ---

    function test_CampaignPagination() public {
        _registerAndVerify(creator, "Alice");
        vm.startPrank(creator);
        platform.createCampaign("C0", GOAL, DURATION);
        platform.createCampaign("C1", GOAL, DURATION);
        platform.createCampaign("C2", GOAL, DURATION);
        vm.stopPrank();

        (CrowdfundingPlatform.CampaignView[] memory p1, uint256 total) = platform.getCampaigns(1, 2);
        assertEq(total, 3);
        assertEq(p1.length, 2);
        assertEq(p1[0].id, 1);
        assertEq(p1[1].id, 2);

        vm.expectRevert(CrowdfundingPlatform.InvalidPaginationLimit.selector);
        platform.getCampaigns(0, 51);
    }

    function test_EmergencyPauseHaltsNewActionsButAllowsRefunds() public {
        uint256 id = _createDefaultCampaign();
        vm.prank(backer1);
        platform.contribute{value: 2 ether}(id);

        vm.prank(admin);
        platform.pause();

        vm.prank(backer2);
        vm.expectRevert(Pausable.EnforcedPause.selector);
        platform.contribute{value: 1 ether}(id);

        vm.prank(creator);
        vm.expectRevert(Pausable.EnforcedPause.selector);
        platform.createCampaign("Paused", GOAL, DURATION);

        // Cancel by admin and backer can still pull refund even while paused!
        vm.prank(admin);
        platform.cancelCampaign(id);

        uint256 balBefore = backer1.balance;
        vm.prank(backer1);
        platform.claimRefund(id);
        assertEq(backer1.balance - balBefore, 2 ether);

        vm.prank(admin);
        platform.unpause();
        vm.prank(creator);
        platform.createCampaign("Resumed", GOAL, DURATION);
    }

    function test_AdminFeeUpdateAndTokenDirectMintBlocked() public {
        vm.prank(admin);
        platform.setPlatformFeeBps(500);
        assertEq(platform.platformFeeBps(), 500);

        vm.prank(admin);
        vm.expectRevert(CrowdfundingPlatform.FeeTooHigh.selector);
        platform.setPlatformFeeBps(1001);

        vm.prank(stranger);
        vm.expectRevert();
        token.mint(stranger, 100 ether);
    }

    // --- 6. Step 4 Security Demo: Reentrancy Attack vs Defense ---

    function test_ReentrancyAttackSucceedsOnVulnerableContract() public {
        VulnerableCrowdfunding vuln = new VulnerableCrowdfunding();
        uint256 id = vuln.createCampaign(10 ether, 1 days);

        // Honest backer deposits 4 ETH
        vm.prank(backer1);
        vuln.contribute{value: 4 ether}(id);

        // Attacker deposits 1 ETH and drains all 5 ETH after deadline
        ReentrancyAttacker attacker = new ReentrancyAttacker(address(vuln));
        attacker.deposit{value: 1 ether}(id);

        vm.warp(block.timestamp + 2 days);
        attacker.attack();

        assertEq(address(vuln).balance, 0);
        assertEq(address(attacker).balance, 5 ether);
    }

    function test_ReentrancyAttackFailsOnSecurePlatform() public {
        uint256 id = _createDefaultCampaign();
        uint64 deadline = platform.getCampaign(id).deadline;

        // Honest backer deposits 3 ETH
        vm.prank(backer1);
        platform.contribute{value: 3 ether}(id);

        // Attacker deposits 1 ETH
        ReentrancyAttacker attacker = new ReentrancyAttacker(address(platform));
        attacker.deposit{value: 1 ether}(id);

        vm.warp(deadline + 1);

        // ReentrancyGuard + CEI blocks recursive claimRefund -> TransferFailed
        vm.expectRevert(CrowdfundingPlatform.TransferFailed.selector);
        attacker.attack();

        // Honest backer's 3 ETH + attacker's 1 ETH remain completely safe
        assertEq(address(platform).balance, 4 ether);
    }

    // --- 7. Foundry Fuzz Tests (Bonus) ---

    function testFuzz_ContributeAndRefundPreservesExactEth(uint96 amount, uint64 warpDelta) public {
        vm.assume(amount > 0 && amount < 5 ether);
        vm.assume(warpDelta >= 1 && warpDelta <= 30 days);

        uint256 id = _createDefaultCampaign();
        uint64 deadline = platform.getCampaign(id).deadline;

        vm.deal(backer1, uint256(amount));
        vm.prank(backer1);
        platform.contribute{value: amount}(id);
        assertEq(platform.totalLockedEth(), amount);

        vm.warp(uint256(deadline) + uint256(warpDelta));
        vm.prank(backer1);
        platform.claimRefund(id);

        assertEq(backer1.balance, amount);
        assertEq(platform.totalLockedEth(), 0);
    }

    function testFuzz_FeeCalculationNeverExceedsTenPercent(uint96 raisedAmount) public {
        vm.assume(raisedAmount >= GOAL && raisedAmount <= 100 ether);
        uint256 id = _createDefaultCampaign();
        uint64 deadline = platform.getCampaign(id).deadline;

        vm.deal(backer1, raisedAmount);
        vm.prank(backer1);
        platform.contribute{value: raisedAmount}(id);

        vm.warp(deadline + 1);
        uint256 creatorBefore = creator.balance;
        vm.prank(creator);
        platform.claimCreatorFunds(id);

        uint256 fee = platform.accumulatedFees();
        assertLe(fee, (uint256(raisedAmount) * platform.MAX_FEE_BPS()) / 10_000);
        assertEq((creator.balance - creatorBefore) + fee, raisedAmount);
    }

    // --- 8. Additional Edge Cases & Coverage Tests ---

    function test_RewardTokenPauseUnpauseAndZeroReverts() public {
        vm.expectRevert(RewardToken.ZeroRecipient.selector);
        new RewardToken(address(0));

        vm.prank(admin);
        token.pause();

        uint256 id = _createDefaultCampaign();
        uint64 deadline = platform.getCampaign(id).deadline;
        vm.prank(backer1);
        platform.contribute{value: 5 ether}(id);
        vm.warp(deadline + 1);

        vm.prank(backer1);
        vm.expectRevert(Pausable.EnforcedPause.selector);
        platform.claimRewards(id);

        vm.prank(admin);
        token.unpause();

        vm.prank(backer1);
        platform.claimRewards(id);
        assertEq(token.balanceOf(backer1), 5 ether * REWARD_RATE);

        vm.prank(admin);
        token.grantRole(token.MINTER_ROLE(), admin);
        vm.startPrank(admin);
        vm.expectRevert(RewardToken.ZeroRecipient.selector);
        token.mint(address(0), 100);
        vm.expectRevert(RewardToken.ZeroMintAmount.selector);
        token.mint(backer1, 0);
        vm.stopPrank();
    }

    function test_CreatorRegistryPauseAndNotRegisteredReverts() public {
        vm.expectRevert(CreatorRegistry.ZeroAddress.selector);
        new CreatorRegistry(address(0));

        vm.expectRevert(CreatorRegistry.CreatorNotRegistered.selector);
        registry.getCreator(stranger);

        vm.prank(moderator);
        vm.expectRevert(CreatorRegistry.CreatorNotRegistered.selector);
        registry.verifyCreator(stranger);

        vm.prank(admin);
        registry.pause();
        vm.prank(creator);
        vm.expectRevert(Pausable.EnforcedPause.selector);
        registry.applyAsCreator("PausedCreator", "ipfs://p");

        vm.prank(admin);
        registry.unpause();
        vm.prank(creator);
        registry.applyAsCreator("ActiveCreator", "ipfs://a");
    }

    function test_WithdrawPlatformFeesZeroReverts() public {
        vm.prank(admin);
        vm.expectRevert(CrowdfundingPlatform.NoFeesToWithdraw.selector);
        platform.withdrawPlatformFees();
    }

    function test_CancelCampaignEdgeCasesAndMissingCampaign() public {
        vm.expectRevert(CrowdfundingPlatform.CampaignNotFound.selector);
        platform.getCampaign(42);

        uint256 id = _createDefaultCampaign();
        vm.prank(creator);
        platform.cancelCampaign(id);

        vm.prank(creator);
        vm.expectRevert(CrowdfundingPlatform.CampaignNotActive.selector);
        platform.cancelCampaign(id);

        vm.prank(backer1);
        vm.expectRevert(CrowdfundingPlatform.CampaignNotActive.selector);
        platform.contribute{value: 1 ether}(id);
    }

    function test_MultipleBackersPullRefundsIndependently() public {
        uint256 id = _createDefaultCampaign();
        uint64 deadline = platform.getCampaign(id).deadline;

        vm.prank(backer1);
        platform.contribute{value: 1.5 ether}(id);
        vm.prank(backer2);
        platform.contribute{value: 2.5 ether}(id);

        vm.warp(deadline + 1);

        uint256 b1Before = backer1.balance;
        uint256 b2Before = backer2.balance;
        vm.prank(backer1);
        platform.claimRefund(id);
        vm.prank(backer2);
        platform.claimRefund(id);

        assertEq(backer1.balance - b1Before, 1.5 ether);
        assertEq(backer2.balance - b2Before, 2.5 ether);
        assertEq(platform.totalLockedEth(), 0);
    }
}
