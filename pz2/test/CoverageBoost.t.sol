// SPDX-License-Identifier: MIT
pragma solidity ^0.8.24;

import {Test} from "forge-std/Test.sol";
import {RewardToken} from "../src/RewardToken.sol";
import {CreatorRegistry} from "../src/CreatorRegistry.sol";
import {CrowdfundingPlatform} from "../src/CrowdfundingPlatform.sol";

contract RevertingReceiver {
    receive() external payable {
        revert("no eth");
    }
}

contract CoverageBoostTest is Test {
    RewardToken internal token;
    CreatorRegistry internal registry;
    CrowdfundingPlatform internal platform;

    address internal admin = makeAddr("admin");
    address internal creator = makeAddr("creator");
    address internal backer = makeAddr("backer");

    function setUp() public {
        vm.startPrank(admin);
        token = new RewardToken(admin);
        registry = new CreatorRegistry(admin);
        platform = new CrowdfundingPlatform(admin, address(registry), address(token), 250, 100);
        token.grantRole(token.MINTER_ROLE(), address(platform));
        registry.grantRole(registry.PLATFORM_ROLE(), address(platform));
        vm.stopPrank();
        vm.deal(backer, 200 ether);
    }

    function _verify(address who) internal {
        vm.prank(who);
        registry.applyAsCreator("Name", "ipfs://m");
        vm.prank(admin);
        registry.verifyCreator(who);
    }

    function test_ConstructorZeroChecksAndFeeAdminRevert() public {
        vm.expectRevert(CrowdfundingPlatform.ZeroAddress.selector);
        new CrowdfundingPlatform(admin, address(0), address(token), 100, 10);

        vm.expectRevert(CrowdfundingPlatform.ZeroAddress.selector);
        new CrowdfundingPlatform(admin, address(registry), address(0), 100, 10);

        vm.prank(backer);
        vm.expectRevert();
        platform.setPlatformFeeBps(100);
    }

    function test_RegistryAllBranches() public {
        // Suspend unregistered
        vm.prank(admin);
        vm.expectRevert(CreatorRegistry.CreatorNotRegistered.selector);
        registry.setSuspended(backer, true);

        // Apply, suspend BEFORE verify, then verifyCreator -> CreatorSuspended
        vm.prank(creator);
        registry.applyAsCreator("Alice", "ipfs://a");
        vm.startPrank(admin);
        registry.setSuspended(creator, true);
        vm.expectRevert(CreatorRegistry.CreatorSuspended.selector);
        registry.verifyCreator(creator);

        // Unsuspend unverified creator (does not grant CREATOR_ROLE)
        registry.setSuspended(creator, false);
        assertFalse(registry.isVerifiedCreator(creator));

        // recordCampaignCreated for unregistered
        registry.grantRole(registry.PLATFORM_ROLE(), admin);
        vm.expectRevert(CreatorRegistry.CreatorNotRegistered.selector);
        registry.recordCampaignCreated(backer);
        vm.stopPrank();

        // Pagination limit > 50 and end <= total vs end > total
        vm.expectRevert(CreatorRegistry.InvalidPaginationLimit.selector);
        registry.getCreators(0, 51);

        (CreatorRegistry.CreatorProfile[] memory p, uint256 total) = registry.getCreators(0, 10);
        assertEq(total, 1);
        assertEq(p.length, 1);
    }

    function test_PlatformAllMissingAndBoundaryBranches() public {
        // Missing campaign IDs
        vm.expectRevert(CrowdfundingPlatform.CampaignNotFound.selector);
        platform.getCampaignState(0);
        vm.expectRevert(CrowdfundingPlatform.CampaignNotFound.selector);
        platform.cancelCampaign(0);
        vm.expectRevert(CrowdfundingPlatform.CampaignNotFound.selector);
        platform.claimCreatorFunds(0);
        vm.expectRevert(CrowdfundingPlatform.CampaignNotFound.selector);
        platform.claimRefund(0);
        vm.expectRevert(CrowdfundingPlatform.CampaignNotFound.selector);
        platform.claimRewards(0);

        // Pagination edge cases: empty, limit=0, end <= total, offset >= total
        vm.expectRevert(CrowdfundingPlatform.InvalidPaginationLimit.selector);
        platform.getCampaigns(0, 0);
        (CrowdfundingPlatform.CampaignView[] memory emptyP, uint256 t0) = platform.getCampaigns(0, 10);
        assertEq(t0, 0);
        assertEq(emptyP.length, 0);

        _verify(creator);
        vm.prank(creator);
        uint256 id = platform.createCampaign("Test", 1 ether, 120);

        (CrowdfundingPlatform.CampaignView[] memory p1, uint256 t1) = platform.getCampaigns(0, 10);
        assertEq(t1, 1);
        assertEq(p1.length, 1);
        (CrowdfundingPlatform.CampaignView[] memory p2, ) = platform.getCampaigns(5, 10);
        assertEq(p2.length, 0);

        // Contribute overflow uint96
        vm.deal(backer, uint256(type(uint96).max) + 10 ether);
        vm.prank(backer);
        vm.expectRevert(CrowdfundingPlatform.GoalOverflow.selector);
        platform.contribute{value: uint256(type(uint96).max) + 1}(id);

        // Rewards revert when goal not reached after deadline
        vm.prank(backer);
        platform.contribute{value: 0.5 ether}(id);
        vm.warp(block.timestamp + 121);
        vm.prank(backer);
        vm.expectRevert(CrowdfundingPlatform.RewardsNotAvailable.selector);
        platform.claimRewards(id);
    }

    function test_CancelledAndWithdrawnBranches() public {
        _verify(creator);
        vm.prank(creator);
        uint256 id = platform.createCampaign("Goal", 1 ether, 120);
        vm.prank(backer);
        platform.contribute{value: 1 ether}(id);
        vm.warp(block.timestamp + 121);

        vm.prank(creator);
        platform.claimCreatorFunds(id);

        // Cannot cancel after withdrawn
        vm.prank(creator);
        vm.expectRevert(CrowdfundingPlatform.AlreadyWithdrawn.selector);
        platform.cancelCampaign(id);

        // Cancelled campaign cannot claimCreatorFunds or claimRewards
        vm.prank(creator);
        uint256 id2 = platform.createCampaign("CancelMe", 1 ether, 120);
        vm.prank(backer);
        platform.contribute{value: 1 ether}(id2);
        vm.prank(creator);
        platform.cancelCampaign(id2);

        vm.prank(creator);
        vm.expectRevert(CrowdfundingPlatform.CampaignNotActive.selector);
        platform.claimCreatorFunds(id2);

        vm.prank(backer);
        vm.expectRevert(CrowdfundingPlatform.RewardsNotAvailable.selector);
        platform.claimRewards(id2);
    }

    function test_TransferFailedBranches() public {
        RevertingReceiver badCreator = new RevertingReceiver();
        _verify(address(badCreator));

        vm.prank(address(badCreator));
        uint256 id = platform.createCampaign("BadCreator", 1 ether, 120);
        vm.prank(backer);
        platform.contribute{value: 1 ether}(id);
        vm.warp(block.timestamp + 121);

        vm.prank(address(badCreator));
        vm.expectRevert(CrowdfundingPlatform.TransferFailed.selector);
        platform.claimCreatorFunds(id);

        // Reverting admin for withdrawPlatformFees
        _verify(creator);
        vm.prank(creator);
        uint256 id2 = platform.createCampaign("GoodCreator", 1 ether, 120);
        vm.prank(backer);
        platform.contribute{value: 1 ether}(id2);
        vm.warp(block.timestamp + 121);
        vm.prank(creator);
        platform.claimCreatorFunds(id2);

        RevertingReceiver badAdmin = new RevertingReceiver();
        vm.startPrank(admin);
        platform.grantRole(platform.DEFAULT_ADMIN_ROLE(), address(badAdmin));
        vm.stopPrank();

        vm.prank(address(badAdmin));
        vm.expectRevert(CrowdfundingPlatform.TransferFailed.selector);
        platform.withdrawPlatformFees();
    }
}
