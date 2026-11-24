// SPDX-License-Identifier: MIT
pragma solidity ^0.8.24;

/// @title IInsurancePool
/// @notice Interface for the parametric insurance liquidity pool.
interface IInsurancePool {
    /// @notice Accepts policy premium ETH into pool assets.
    function receivePremium() external payable;

    /// @notice Locks collateral for an active policy.
    /// @param amount Payout amount to reserve.
    function lockCollateral(uint256 amount) external;

    /// @notice Releases collateral when a policy expires without payout.
    /// @param amount Reserved payout amount to unlock.
    function releaseCollateral(uint256 amount) external;

    /// @notice Credits a pull-payment payout to a policy holder.
    /// @param holder Recipient address.
    /// @param amount Payout amount in wei.
    function creditPayout(address holder, uint256 amount) external;
}
