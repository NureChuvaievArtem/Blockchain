import { useCallback, useEffect, useMemo, useState } from "react";
import { BrowserProvider, Contract, formatEther, parseEther } from "ethers";
import { decodeContractError, PLATFORM_ABI, REGISTRY_ABI, TOKEN_ABI } from "./abi";

declare global {
  interface Window {
    ethereum?: {
      request: (args: { method: string; params?: unknown[] }) => Promise<unknown>;
      on?: (event: string, cb: (...args: unknown[]) => void) => void;
      removeListener?: (event: string, cb: (...args: unknown[]) => void) => void;
    };
  }
}

interface CampaignItem {
  id: number;
  creator: string;
  goal: bigint;
  deadline: number;
  raised: bigint;
  withdrawn: boolean;
  cancelled: boolean;
  state: number;
  title: string;
  myContribution: bigint;
  myRewardsClaimed: boolean;
}

const STATE_LABELS = ["Active", "Successful", "Failed", "PaidOut", "Cancelled"];
const SUPPORTED_CHAINS: Record<number, string> = {
  31337: "Anvil Local (31337)",
  11155111: "Sepolia Testnet (11155111)",
};

export default function App() {
  const [account, setAccount] = useState<string>("");
  const [ethBalance, setEthBalance] = useState<string>("0");
  const [cfwBalance, setCfwBalance] = useState<string>("0");
  const [chainId, setChainId] = useState<number | null>(null);
  const [isVerified, setIsVerified] = useState<boolean>(false);
  const [isModerator, setIsModerator] = useState<boolean>(false);

  const [platformAddr, setPlatformAddr] = useState<string>(
    import.meta.env.VITE_PLATFORM_ADDRESS || ""
  );
  const [registryAddr, setRegistryAddr] = useState<string>(
    import.meta.env.VITE_REGISTRY_ADDRESS || ""
  );
  const [tokenAddr, setTokenAddr] = useState<string>(
    import.meta.env.VITE_TOKEN_ADDRESS || ""
  );

  const [campaigns, setCampaigns] = useState<CampaignItem[]>([]);
  const [feeBps, setFeeBps] = useState<number>(250);
  const [paused, setPaused] = useState<boolean>(false);

  const [txStatus, setTxStatus] = useState<{
    kind: "pending" | "confirmed" | "error";
    text: string;
  } | null>(null);
  const [eventLog, setEventLog] = useState<string[]>([]);

  // Form states
  const [creatorName, setCreatorName] = useState("Alice Studio");
  const [verifyTarget, setVerifyTarget] = useState("");
  const [title, setTitle] = useState("Open Solar Sensor");
  const [goalEth, setGoalEth] = useState("1.0");
  const [durationSec, setDurationSec] = useState("3600");
  const [contribAmount, setContribAmount] = useState<Record<number, string>>({});

  const networkOk = chainId !== null && chainId in SUPPORTED_CHAINS;

  const provider = useMemo(
    () => (window.ethereum ? new BrowserProvider(window.ethereum) : null),
    []
  );

  const connectWallet = useCallback(async () => {
    if (!window.ethereum || !provider) {
      setTxStatus({ kind: "error", text: "MetaMask is not installed." });
      return;
    }
    try {
      const accounts = (await window.ethereum.request({
        method: "eth_requestAccounts",
      })) as string[];
      const net = await provider.getNetwork();
      setAccount(accounts[0] || "");
      setChainId(Number(net.chainId));
    } catch (err) {
      setTxStatus({ kind: "error", text: decodeContractError(err) });
    }
  }, [provider]);

  const switchAccount = useCallback(async () => {
    if (!window.ethereum || !provider) return;
    try {
      await window.ethereum.request({
        method: "wallet_requestPermissions",
        params: [{ eth_accounts: {} }],
      });
      const accounts = (await window.ethereum.request({
        method: "eth_accounts",
      })) as string[];
      const net = await provider.getNetwork();
      setAccount(accounts[0] || "");
      setChainId(Number(net.chainId));
    } catch (err) {
      setTxStatus({ kind: "error", text: decodeContractError(err) });
    }
  }, [provider]);

  const switchToSepolia = async () => {
    if (!window.ethereum) return;
    try {
      await window.ethereum.request({
        method: "wallet_switchEthereumChain",
        params: [{ chainId: "0xaa36a7" }],
      });
    } catch (err) {
      setTxStatus({ kind: "error", text: decodeContractError(err) });
    }
  };

  const refreshState = useCallback(async () => {
    if (!provider || !account || !networkOk) return;
    try {
      const bal = await provider.getBalance(account);
      setEthBalance(formatEther(bal));

      if (!platformAddr) return;
      const platform = new Contract(platformAddr, PLATFORM_ABI, provider);

      const resolvedReg = registryAddr || (await platform.CREATOR_REGISTRY());
      const resolvedTok = tokenAddr || (await platform.REWARD_TOKEN());
      if (!registryAddr) setRegistryAddr(resolvedReg);
      if (!tokenAddr) setTokenAddr(resolvedTok);

      const [fee, isPaused, paged] = await Promise.all([
        platform.platformFeeBps(),
        platform.paused(),
        platform.getCampaigns(0, 20),
      ]);
      setFeeBps(Number(fee));
      setPaused(Boolean(isPaused));

      const registry = new Contract(resolvedReg, REGISTRY_ABI, provider);
      const token = new Contract(resolvedTok, TOKEN_ABI, provider);

      const [verified, modRole, cfwBal] = await Promise.all([
        registry.isVerifiedCreator(account),
        registry.MODERATOR_ROLE().then((r: string) => registry.hasRole(r, account)),
        token.balanceOf(account),
      ]);
      setIsVerified(Boolean(verified));
      setIsModerator(Boolean(modRole));
      setCfwBalance(formatEther(cfwBal));

      const list: CampaignItem[] = await Promise.all(
        paged.page.map(async (c: Record<string, unknown>) => {
          const id = Number(c.id);
          const [myContrib, myClaimed] = await Promise.all([
            platform.contributions(id, account),
            platform.rewardClaimed(id, account),
          ]);
          return {
            id,
            creator: String(c.creator),
            goal: BigInt(c.goal as string),
            deadline: Number(c.deadline),
            raised: BigInt(c.raised as string),
            withdrawn: Boolean(c.withdrawn),
            cancelled: Boolean(c.cancelled),
            state: Number(c.state),
            title: String(c.title),
            myContribution: BigInt(myContrib),
            myRewardsClaimed: Boolean(myClaimed),
          };
        })
      );
      setCampaigns(list);
    } catch (err) {
      setTxStatus({ kind: "error", text: decodeContractError(err) });
    }
  }, [provider, account, networkOk, platformAddr, registryAddr, tokenAddr]);

  useEffect(() => {
    refreshState();
  }, [refreshState]);

  // Listen to MetaMask account/chain changes
  useEffect(() => {
    if (!window.ethereum?.on) return;
    const onAccounts = (accs: unknown) => {
      const list = accs as string[];
      setAccount(list[0] || "");
    };
    const onChain = (hexId: unknown) => {
      setChainId(parseInt(String(hexId), 16));
    };
    window.ethereum.on("accountsChanged", onAccounts);
    window.ethereum.on("chainChanged", onChain);
    return () => {
      window.ethereum?.removeListener?.("accountsChanged", onAccounts);
      window.ethereum?.removeListener?.("chainChanged", onChain);
    };
  }, []);

  // Subscribe to contract events for live auto-refresh
  useEffect(() => {
    if (!provider || !platformAddr || !networkOk) return;
    const platform = new Contract(platformAddr, PLATFORM_ABI, provider);

    const logAndRefresh = (label: string) => {
      setEventLog((prev) => [`${new Date().toLocaleTimeString()}: ${label}`, ...prev].slice(0, 8));
      refreshState();
    };

    const onCreated = (id: bigint, creator: string, cTitle: string) =>
      logAndRefresh(`CampaignCreated #${id} "${cTitle}" by ${creator.slice(0, 8)}...`);
    const onContrib = (id: bigint, backer: string, amt: bigint) =>
      logAndRefresh(`Contributed ${formatEther(amt)} ETH to #${id} by ${backer.slice(0, 8)}...`);
    const onRefund = (id: bigint, backer: string, amt: bigint) =>
      logAndRefresh(`RefundClaimed ${formatEther(amt)} ETH from #${id} by ${backer.slice(0, 8)}...`);
    const onPayout = (id: bigint, creator: string, payout: bigint) =>
      logAndRefresh(`CreatorFundsClaimed ${formatEther(payout)} ETH from #${id} by ${creator.slice(0, 8)}...`);
    const onRewards = (id: bigint, backer: string, tokens: bigint) =>
      logAndRefresh(`RewardsClaimed ${formatEther(tokens)} CFW for #${id} by ${backer.slice(0, 8)}...`);

    platform.on("CampaignCreated", onCreated);
    platform.on("Contributed", onContrib);
    platform.on("RefundClaimed", onRefund);
    platform.on("CreatorFundsClaimed", onPayout);
    platform.on("RewardsClaimed", onRewards);

    return () => {
      platform.off("CampaignCreated", onCreated);
      platform.off("Contributed", onContrib);
      platform.off("RefundClaimed", onRefund);
      platform.off("CreatorFundsClaimed", onPayout);
      platform.off("RewardsClaimed", onRewards);
    };
  }, [provider, platformAddr, networkOk, refreshState]);

  const sendTx = async (label: string, fn: () => Promise<{ hash: string; wait: () => Promise<unknown> }>) => {
    try {
      setTxStatus({ kind: "pending", text: `${label}: waiting for MetaMask / confirmation...` });
      const tx = await fn();
      setTxStatus({ kind: "pending", text: `${label}: pending (${tx.hash.slice(0, 12)}...)` });
      await tx.wait();
      setTxStatus({ kind: "confirmed", text: `${label}: confirmed!` });
      await refreshState();
    } catch (err) {
      setTxStatus({ kind: "error", text: decodeContractError(err) });
    }
  };

  const withPlatform = async () => {
    if (!provider) throw new Error("No provider");
    const signer = await provider.getSigner();
    return new Contract(platformAddr, PLATFORM_ABI, signer);
  };

  const withRegistry = async () => {
    if (!provider) throw new Error("No provider");
    const signer = await provider.getSigner();
    return new Contract(registryAddr, REGISTRY_ABI, signer);
  };

  return (
    <div className="container">
      <header>
        <div>
          <h1 style={{ margin: 0 }}>CrowdFund dApp (ПЗ 2)</h1>
          <small>
            Network:{" "}
            {chainId !== null
              ? SUPPORTED_CHAINS[chainId] || `Unsupported (${chainId})`
              : "Not connected"}
          </small>
        </div>
        <div className="row">
          {chainId !== null && !networkOk && (
            <button className="secondary" onClick={switchToSepolia}>
              Switch to Sepolia
            </button>
          )}
          {account && (
            <button className="secondary" onClick={switchAccount}>
              Switch Account
            </button>
          )}
          <button onClick={connectWallet}>
            {account ? `${account.slice(0, 6)}...${account.slice(-4)}` : "Connect MetaMask"}
          </button>
        </div>
      </header>

      {txStatus && (
        <div className={`status-box status-${txStatus.kind}`}>
          <strong>{txStatus.kind.toUpperCase()}:</strong> {txStatus.text}
        </div>
      )}

      <div className="card">
        <h3>Contract Configuration & Wallet</h3>
        <div className="row" style={{ marginBottom: 10 }}>
          <input
            style={{ flex: 1, minWidth: 260 }}
            placeholder="CrowdfundingPlatform address (0x...)"
            value={platformAddr}
            onChange={(e) => setPlatformAddr(e.target.value.trim())}
          />
          <button className="secondary" onClick={refreshState} disabled={!account || !platformAddr}>
            Load Contracts
          </button>
        </div>
        {account && (
          <div className="row">
            <span className="badge">ETH: {Number(ethBalance).toFixed(4)}</span>
            <span className="badge">CFW: {Number(cfwBalance).toFixed(2)}</span>
            <span className={`badge ${isVerified ? "ok" : "warn"}`}>
              {isVerified ? "Verified Creator" : "Backer / Unverified"}
            </span>
            {isModerator && <span className="badge ok">Moderator</span>}
            <span className="badge">Fee: {(feeBps / 100).toFixed(2)}%</span>
            {paused && <span className="badge err">PAUSED</span>}
          </div>
        )}
      </div>

      <div className="grid">
        <div className="card">
          <h3>1. Creator Registry</h3>
          <div className="row" style={{ marginBottom: 10 }}>
            <input
              placeholder="Creator Name"
              value={creatorName}
              onChange={(e) => setCreatorName(e.target.value)}
            />
            <button
              disabled={!account || !registryAddr || isVerified}
              onClick={() =>
                sendTx("Apply as Creator", async () => {
                  const reg = await withRegistry();
                  return reg.applyAsCreator(creatorName, "ipfs://creator");
                })
              }
            >
              Apply as Creator
            </button>
          </div>
          {isModerator && (
            <div className="row">
              <input
                style={{ flex: 1 }}
                placeholder="Creator address to verify (0x...)"
                value={verifyTarget}
                onChange={(e) => setVerifyTarget(e.target.value.trim())}
              />
              <button
                onClick={() =>
                  sendTx("Verify Creator", async () => {
                    const reg = await withRegistry();
                    return reg.verifyCreator(verifyTarget || account);
                  })
                }
              >
                Verify
              </button>
            </div>
          )}
        </div>

        <div className="card">
          <h3>2. Create Campaign</h3>
          <div className="row">
            <input
              placeholder="Campaign Title"
              value={title}
              onChange={(e) => setTitle(e.target.value)}
            />
            <input
              style={{ width: 90 }}
              placeholder="Goal ETH"
              value={goalEth}
              onChange={(e) => setGoalEth(e.target.value)}
            />
            <input
              style={{ width: 100 }}
              placeholder="Duration (s)"
              value={durationSec}
              onChange={(e) => setDurationSec(e.target.value)}
            />
            <button
              disabled={!account || !platformAddr}
              onClick={() =>
                sendTx("Create Campaign", async () => {
                  const p = await withPlatform();
                  return p.createCampaign(title, parseEther(goalEth || "0"), Number(durationSec));
                })
              }
            >
              Create
            </button>
          </div>
        </div>
      </div>

      <div className="card">
        <h3>3. Campaigns ({campaigns.length})</h3>
        {campaigns.length === 0 ? (
          <p>No campaigns loaded yet.</p>
        ) : (
          campaigns.map((c) => (
            <div key={c.id} className="card" style={{ marginBottom: 10 }}>
              <div className="row" style={{ justifyContent: "space-between" }}>
                <strong>
                  #{c.id} — {c.title}
                </strong>
                <span className="badge">{STATE_LABELS[c.state] || "Unknown"}</span>
              </div>
              <p style={{ margin: "6px 0", fontSize: 13 }}>
                Creator: {c.creator} | Raised: {formatEther(c.raised)} / {formatEther(c.goal)} ETH |
                Deadline: {new Date(c.deadline * 1000).toLocaleString()} | My contribution:{" "}
                {formatEther(c.myContribution)} ETH
              </p>
              <div className="row">
                <input
                  style={{ width: 100 }}
                  placeholder="ETH"
                  value={contribAmount[c.id] ?? "0.5"}
                  onChange={(e) =>
                    setContribAmount((prev) => ({ ...prev, [c.id]: e.target.value }))
                  }
                />
                <button
                  onClick={() =>
                    sendTx(`Contribute #${c.id}`, async () => {
                      const p = await withPlatform();
                      return p.contribute(c.id, {
                        value: parseEther(contribAmount[c.id] ?? "0.5"),
                      });
                    })
                  }
                >
                  Contribute
                </button>
                <button
                  className="secondary"
                  onClick={() =>
                    sendTx(`Claim Refund #${c.id}`, async () => {
                      const p = await withPlatform();
                      return p.claimRefund(c.id);
                    })
                  }
                >
                  Claim Refund
                </button>
                <button
                  className="secondary"
                  onClick={() =>
                    sendTx(`Claim Payout #${c.id}`, async () => {
                      const p = await withPlatform();
                      return p.claimCreatorFunds(c.id);
                    })
                  }
                >
                  Creator Payout
                </button>
                <button
                  className="secondary"
                  onClick={() =>
                    sendTx(`Claim CFW #${c.id}`, async () => {
                      const p = await withPlatform();
                      return p.claimRewards(c.id);
                    })
                  }
                >
                  Claim CFW
                </button>
                <button
                  className="danger"
                  onClick={() =>
                    sendTx(`Cancel #${c.id}`, async () => {
                      const p = await withPlatform();
                      return p.cancelCampaign(c.id);
                    })
                  }
                >
                  Cancel
                </button>
              </div>
            </div>
          ))
        )}
      </div>

      <div className="card">
        <h3>Live Contract Events</h3>
        {eventLog.length === 0 ? (
          <small>Listening for events...</small>
        ) : (
          <ul style={{ margin: 0, paddingLeft: 18 }}>
            {eventLog.map((item, i) => (
              <li key={i} style={{ fontSize: 13 }}>
                {item}
              </li>
            ))}
          </ul>
        )}
      </div>
    </div>
  );
}
