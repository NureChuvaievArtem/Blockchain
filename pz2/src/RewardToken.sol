// SPDX-License-Identifier: MIT
pragma solidity ^0.8.24;

import {ERC20} from "@openzeppelin/contracts/token/ERC20/ERC20.sol";
import {AccessControl} from "@openzeppelin/contracts/access/AccessControl.sol";
import {Pausable} from "@openzeppelin/contracts/utils/Pausable.sol";
import {IRewardToken} from "./interfaces/IRewardToken.sol";

/// @title RewardToken
/// @notice ERC-20 reward token minted to backers of successful crowdfunding campaigns.
contract RewardToken is ERC20, AccessControl, Pausable, IRewardToken {
    /// @notice Role allowed to mint reward tokens (assigned to CrowdfundingPlatform).
    bytes32 public constant MINTER_ROLE = keccak256("MINTER_ROLE");

    /// @notice Emitted when reward tokens are minted to a backer.
    /// @param to Recipient address.
    /// @param amount Amount of tokens minted.
    event RewardsMinted(address indexed to, uint256 amount);

    /// @notice Thrown when attempting to mint zero tokens.
    error ZeroMintAmount();

    /// @notice Thrown when recipient address is zero.
    error ZeroRecipient();

    /// @notice Initializes the ERC-20 token and assigns admin role.
    /// @param admin Address receiving DEFAULT_ADMIN_ROLE.
    constructor(address admin) ERC20("CrowdFund Reward", "CFW") {
        if (admin == address(0)) revert ZeroRecipient();
        _grantRole(DEFAULT_ADMIN_ROLE, admin);
    }

    /// @notice Mints reward tokens to a backer. Callable only by MINTER_ROLE when not paused.
    /// @param to Recipient address.
    /// @param amount Amount of tokens in 18-decimal units.
    function mint(address to, uint256 amount) external override onlyRole(MINTER_ROLE) whenNotPaused {
        if (to == address(0)) revert ZeroRecipient();
        if (amount == 0) revert ZeroMintAmount();
        _mint(to, amount);
        emit RewardsMinted(to, amount);
    }

    /// @notice Pauses token minting in case of an emergency.
    function pause() external onlyRole(DEFAULT_ADMIN_ROLE) {
        _pause();
    }

    /// @notice Resumes token minting.
    function unpause() external onlyRole(DEFAULT_ADMIN_ROLE) {
        _unpause();
    }
}
