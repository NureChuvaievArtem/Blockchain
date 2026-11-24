// SPDX-License-Identifier: MIT
pragma solidity ^0.8.24;

/// @title VulnerableCrowdfunding
/// @notice Deliberately vulnerable contract (violates CEI, no ReentrancyGuard) for Step 4 security demo.
contract VulnerableCrowdfunding {
    struct Campaign {
        uint256 goal;
        uint256 deadline;
        uint256 raised;
    }

    mapping(uint256 => Campaign) public campaigns;
    mapping(uint256 => mapping(address => uint256)) public contributions;
    uint256 public campaignCount;

    error CampaignNotFailed();
    error NothingToRefund();
    error TransferFailed();

    /// @notice Creates a simple campaign for the reentrancy demo.
    function createCampaign(uint256 goal, uint256 duration) external returns (uint256 id) {
        id = campaignCount++;
        campaigns[id] = Campaign({goal: goal, deadline: block.timestamp + duration, raised: 0});
    }

    /// @notice Accepts ETH contributions.
    function contribute(uint256 id) external payable {
        campaigns[id].raised += msg.value;
        contributions[id][msg.sender] += msg.value;
    }

    /// @notice VULNERABLE: sends ETH before zeroing contributions[id][msg.sender] (violates CEI).
    function claimRefund(uint256 id) external {
        Campaign storage c = campaigns[id];
        if (block.timestamp < c.deadline || c.raised >= c.goal) revert CampaignNotFailed();

        uint256 amount = contributions[id][msg.sender];
        if (amount == 0) revert NothingToRefund();

        // BUG: External interaction happens BEFORE state effect!
        (bool ok, ) = payable(msg.sender).call{value: amount}("");
        if (!ok) revert TransferFailed();

        contributions[id][msg.sender] = 0;
    }
}
