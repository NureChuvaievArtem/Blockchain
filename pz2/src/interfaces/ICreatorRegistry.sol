// SPDX-License-Identifier: MIT
pragma solidity ^0.8.24;

/// @title ICreatorRegistry
/// @notice Interface for checking creator verification and tracking campaign counts.
interface ICreatorRegistry {
    /// @notice Returns true if an account is a verified, non-suspended creator.
    /// @param account Address to check.
    function isVerifiedCreator(address account) external view returns (bool);

    /// @notice Increments the campaign counter for a verified creator.
    /// @param creator Address of the campaign creator.
    function recordCampaignCreated(address creator) external;
}
