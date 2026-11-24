// SPDX-License-Identifier: MIT
pragma solidity ^0.8.24;

/// @title IRewardToken
/// @notice Interface for minting ERC-20 reward tokens to campaign backers.
interface IRewardToken {
    /// @notice Mints reward tokens to a backer.
    /// @param to Recipient address.
    /// @param amount Token amount in wei (18 decimals).
    function mint(address to, uint256 amount) external;
}
