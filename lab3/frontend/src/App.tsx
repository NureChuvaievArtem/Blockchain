import { useCallback, useEffect, useMemo, useState } from "react";
import { BrowserProvider, Contract, formatEther, parseEther } from "ethers";
import { API_BASE, DEFAULT_CONTRACTS, MANAGER_ABI, POLICY_STATES, POOL_ABI, REGISTRY_ABI, decodeError } from "./abi";

interface QuoteResult {
  flight_code: string;
  flight_id: string;
  input_hash: string;
  probability: number;
  confidence_label: string;
  premium_eth: number;
  model_version: string;
  model_hash: string;
  top_factors: { feature: string; value: string | number; delta_prob: number; impact: string }[];
  quote: { flightId: string; payout: string | number; premium: string | number; deadline: number; modelHash: string };
  signature: string;
  signer: string;
}

interface PolicyRow {
  id: number;
  holder: string;
  payout: string;
  premium: string;
  departureTs: number;
  state: string;
  flightId: string;
  modelHash: string;
}

const FIELD_LABELS: Record<string, string> = {
  flight_code: "Рейс",
  origin: "Аеропорт",
  carrier: "Перевізник",
  month: "Місяць",
  sched_dep_hour: "Година вильоту",
  distance: "Дистанція (милі)",
  wind_speed: "Вітер (mph)",
  precip: "Опади (in)",
  payout_eth: "Виплата (ETH)",
  delay_min: "Затримка (хв)",
};

function formatApiError(detail: unknown): string {
  if (typeof detail === "string") return detail;
  if (!Array.isArray(detail)) return JSON.stringify(detail);
  return detail
    .map((item: any) => {
      const loc = Array.isArray(item?.loc) ? item.loc[item.loc.length - 1] : "";
      const label = FIELD_LABELS[String(loc)] || String(loc || "Поле");
      const ctx = item?.ctx || {};
      if (item?.type === "less_than_equal") return `${label}: значення має бути ≤ ${ctx.le}`;
      if (item?.type === "greater_than_equal") return `${label}: значення має бути ≥ ${ctx.ge}`;
      if (item?.type === "greater_than") return `${label}: значення має бути > ${ctx.gt}`;
      if (item?.type === "string_too_short") return `${label}: мінімум ${ctx.min_length} символи`;
      if (item?.type === "string_too_long") return `${label}: максимум ${ctx.max_length} символів`;
      if (item?.type === "float_parsing" || item?.type === "int_parsing") return `${label}: введіть коректне число`;
      return `${label}: ${item?.msg || "некоректне значення"}`;
    })
    .join("; ");
}

export default function App() {
  const [tab, setTab] = useState<"client" | "lp_admin" | "audit">("client");
  const [account, setAccount] = useState("");
  const [chainId, setChainId] = useState<number | null>(null);
  const [status, setStatus] = useState<{ kind: "pending" | "confirmed" | "error"; text: string; tx?: string } | null>(null);

  // Chain stats
  const [poolAssets, setPoolAssets] = useState("0");
  const [poolLocked, setPoolLocked] = useState("0");
  const [myShares, setMyShares] = useState("0");
  const [myPending, setMyPending] = useState("0");
  const [policies, setPolicies] = useState<PolicyRow[]>([]);

  // Quote form
  const [flightCode, setFlightCode] = useState("UA101");
  const [origin, setOrigin] = useState("JFK");
  const [carrier, setCarrier] = useState("UA");
  const [month, setMonth] = useState(12);
  const [hour, setHour] = useState(19);
  const [distance, setDistance] = useState(2475);
  const [windSpeed, setWindSpeed] = useState(18);
  const [precip, setPrecip] = useState(0.1);
  const [payoutEth, setPayoutEth] = useState("0.001");
  const [fieldErrors, setFieldErrors] = useState<Record<string, string>>({});
  const [quoteRes, setQuoteRes] = useState<QuoteResult | null>(null);
  const [lastBuyTx, setLastBuyTx] = useState("");

  // LP & Admin & Oracle
  const [lpAmount, setLpAmount] = useState("0.002");
  const [obsDelay, setObsDelay] = useState(85);
  const [selectedFlightId, setSelectedFlightId] = useState("");
  const [oracleLogs, setOracleLogs] = useState<any[]>([]);
  const [auditData, setAuditData] = useState<any>(null);
  const [driftData, setDriftData] = useState<Record<string, number>>({});
  const [integrityRes, setIntegrityRes] = useState<any>(null);

  const provider = useMemo(() => (window.ethereum ? new BrowserProvider(window.ethereum) : null), []);

  const connect = async () => {
    if (!window.ethereum || !provider) {
      setStatus({ kind: "error", text: "MetaMask не встановлено." });
      return;
    }
    const accs = (await window.ethereum.request({ method: "eth_requestAccounts" })) as string[];
    const net = await provider.getNetwork();
    setAccount(accs[0] || "");
    setChainId(Number(net.chainId));
  };

  const switchAccount = async () => {
    if (!window.ethereum || !provider) return;
    await window.ethereum.request({ method: "wallet_requestPermissions", params: [{ eth_accounts: {} }] });
    const accs = (await window.ethereum.request({ method: "eth_accounts" })) as string[];
    setAccount(accs[0] || "");
  };

  const refreshChain = useCallback(async () => {
    if (!provider || !account) return;
    try {
      const pool = new Contract(DEFAULT_CONTRACTS.pool, POOL_ABI, provider);
      const mgr = new Contract(DEFAULT_CONTRACTS.manager, MANAGER_ABI, provider);
      const [assets, locked, shares, pend, totalPol] = await Promise.all([
        pool.totalAssets(),
        pool.totalLockedCollateral(),
        pool.lpShares(account),
        pool.pendingPayouts(account),
        mgr.nextPolicyId(),
      ]);
      setPoolAssets(formatEther(assets));
      setPoolLocked(formatEther(locked));
      setMyShares(formatEther(shares));
      setMyPending(formatEther(pend));

      if (Number(totalPol) > 0) {
        const raw = await mgr.getPolicies(0, 20);
        setPolicies(
          raw.map((p: any, i: number) => ({
            id: i,
            holder: p.holder,
            payout: formatEther(p.payout),
            premium: formatEther(p.premium),
            departureTs: Number(p.departureTs),
            state: POLICY_STATES[Number(p.state)] || String(p.state),
            flightId: p.flightId,
            modelHash: p.modelHash,
          }))
        );
      }
    } catch (e) {
      console.error(e);
    }
  }, [provider, account]);

  const refreshBackend = useCallback(async () => {
    try {
      const [oRes, aRes, mRes] = await Promise.all([
        fetch(`${API_BASE}/api/oracle/status`).then((r) => r.json()),
        fetch(`${API_BASE}/api/audit/decisions`).then((r) => r.json()),
        fetch(`${API_BASE}/api/metrics`).then((r) => (r.ok ? r.json() : null)),
      ]);
      setOracleLogs(oRes.logs || []);
      setAuditData(aRes);
      if (mRes?.drift_psi) setDriftData(mRes.drift_psi);
    } catch {
      /* backend optional during static preview */
    }
  }, []);

  useEffect(() => {
    refreshChain();
    refreshBackend();
  }, [refreshChain, refreshBackend]);

  const validateQuoteForm = (): Record<string, string> => {
    const errs: Record<string, string> = {};
    if (flightCode.trim().length < 2 || flightCode.trim().length > 24) errs.flightCode = "Від 2 до 24 символів";
    if (carrier.trim().length < 2 || carrier.trim().length > 3) errs.carrier = "Код 2–3 літери (напр. UA)";
    if (!Number.isInteger(month) || month < 1 || month > 12) errs.month = "Ціле число від 1 до 12";
    if (!Number.isInteger(hour) || hour < 0 || hour > 23) errs.hour = "Ціле число від 0 до 23";
    if (!Number.isFinite(distance) || distance <= 50 || distance > 6000) errs.distance = "Від 51 до 6000 миль";
    if (!Number.isFinite(windSpeed) || windSpeed < 0 || windSpeed > 100) errs.windSpeed = "Від 0 до 100 mph";
    if (!Number.isFinite(precip) || precip < 0 || precip > 10) errs.precip = "Від 0 до 10 in";
    const pEth = Number(payoutEth);
    if (!payoutEth.trim() || !Number.isFinite(pEth) || pEth <= 0 || pEth > 10) errs.payoutEth = "Від 0.0001 до 10 ETH";
    return errs;
  };

  const ensureWalletReady = (): boolean => {
    if (!provider || !account) {
      setStatus({ kind: "error", text: "Спочатку підключіть MetaMask." });
      return false;
    }
    if (chainId !== 11155111) {
      setStatus({ kind: "error", text: "Перемкніть мережу в MetaMask на Sepolia (chainId 11155111)." });
      return false;
    }
    return true;
  };

  const requestQuote = async () => {
    const errs = validateQuoteForm();
    setFieldErrors(errs);
    if (Object.keys(errs).length > 0) {
      setStatus({ kind: "error", text: `Перевірте форму: ${Object.values(errs).join("; ")}` });
      return;
    }
    setStatus({ kind: "pending", text: "Запит ML-котирування та підпису EIP-712..." });
    try {
      const res = await fetch(`${API_BASE}/api/quote`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          flight_code: flightCode.trim(),
          origin,
          carrier: carrier.trim().toUpperCase(),
          month: Number(month),
          day_of_week: 4,
          sched_dep_hour: Number(hour),
          distance: Number(distance),
          wind_speed: Number(windSpeed),
          precip: Number(precip),
          payout_eth: Number(payoutEth),
          chain_id: chainId || 11155111,
          verifying_contract: DEFAULT_CONTRACTS.manager,
        }),
      });
      if (!res.ok) {
        const err = await res.json();
        throw new Error(formatApiError(err.detail));
      }
      const data: QuoteResult = await res.json();
      setQuoteRes(data);
      setStatus({ kind: "confirmed", text: `Отримано ML-котирування (${data.model_version}).` });
    } catch (e) {
      setStatus({ kind: "error", text: decodeError(e) });
    }
  };

  const buyPolicy = async () => {
    if (!quoteRes || !ensureWalletReady() || !provider) return;
    try {
      setStatus({ kind: "pending", text: "Очікування підтвердження buyPolicy в MetaMask..." });
      const signer = await provider.getSigner();
      const mgr = new Contract(DEFAULT_CONTRACTS.manager, MANAGER_ABI, signer);
      const depTs = Math.floor(Date.now() / 1000) + 10800;
      const qTuple = [
        quoteRes.quote.flightId,
        BigInt(quoteRes.quote.payout),
        BigInt(quoteRes.quote.premium),
        BigInt(quoteRes.quote.deadline),
        quoteRes.quote.modelHash,
      ];
      const tx = await mgr.buyPolicy(quoteRes.flight_id, BigInt(quoteRes.quote.payout), depTs, qTuple, quoteRes.signature, {
        value: BigInt(quoteRes.quote.premium),
      });
      setStatus({ kind: "pending", text: `Транзакція надіслана: ${tx.hash}`, tx: tx.hash });
      await tx.wait();
      setLastBuyTx(tx.hash);
      setStatus({ kind: "confirmed", text: "Поліс успішно придбано!", tx: tx.hash });
      refreshChain();
      refreshBackend();
    } catch (e) {
      setStatus({ kind: "error", text: decodeError(e) });
    }
  };

  const depositLp = async () => {
    if (!ensureWalletReady() || !provider) return;
    const amt = Number(lpAmount);
    if (!lpAmount.trim() || !Number.isFinite(amt) || amt <= 0 || amt > 10) {
      setStatus({ kind: "error", text: "Сума депозиту ліквідності має бути від 0.0001 до 10 ETH." });
      return;
    }
    try {
      const signer = await provider.getSigner();
      const pool = new Contract(DEFAULT_CONTRACTS.pool, POOL_ABI, signer);
      const tx = await pool.depositLiquidity({ value: parseEther(lpAmount) });
      setStatus({ kind: "pending", text: "Депозит у пул...", tx: tx.hash });
      await tx.wait();
      setStatus({ kind: "confirmed", text: "Ліквідність внесено!", tx: tx.hash });
      refreshChain();
    } catch (e) {
      setStatus({ kind: "error", text: decodeError(e) });
    }
  };

  const withdrawLp = async () => {
    if (!ensureWalletReady() || !provider) return;
    const amt = Number(lpAmount);
    if (!lpAmount.trim() || !Number.isFinite(amt) || amt <= 0) {
      setStatus({ kind: "error", text: "Вкажіть коректну кількість часток (> 0) для виводу." });
      return;
    }
    if (amt > Number(myShares)) {
      setStatus({ kind: "error", text: `Недостатньо часток для виводу (доступно: ${myShares}).` });
      return;
    }
    try {
      const signer = await provider.getSigner();
      const pool = new Contract(DEFAULT_CONTRACTS.pool, POOL_ABI, signer);
      const tx = await pool.withdrawLiquidity(parseEther(lpAmount));
      setStatus({ kind: "pending", text: "Вивід ліквідності з пулу...", tx: tx.hash });
      await tx.wait();
      setStatus({ kind: "confirmed", text: "Ліквідність виведено!", tx: tx.hash });
      refreshChain();
    } catch (e) {
      setStatus({ kind: "error", text: decodeError(e) });
    }
  };

  const settlePolicyById = async (policyId: number) => {
    if (!ensureWalletReady() || !provider) return;
    try {
      const signer = await provider.getSigner();
      const mgr = new Contract(DEFAULT_CONTRACTS.manager, MANAGER_ABI, signer);
      const tx = await mgr.settlePolicy(policyId);
      setStatus({ kind: "pending", text: `Розрахунок поліса #${policyId}...`, tx: tx.hash });
      await tx.wait();
      setStatus({ kind: "confirmed", text: `Поліс #${policyId} розраховано!`, tx: tx.hash });
      refreshChain();
    } catch (e) {
      setStatus({ kind: "error", text: decodeError(e) });
    }
  };

  const claimMyPayout = async () => {
    if (!ensureWalletReady() || !provider) return;
    try {
      const signer = await provider.getSigner();
      const pool = new Contract(DEFAULT_CONTRACTS.pool, POOL_ABI, signer);
      const tx = await pool.claimPayout();
      setStatus({ kind: "pending", text: "Вивід виплати...", tx: tx.hash });
      await tx.wait();
      setStatus({ kind: "confirmed", text: "Виплату отримано!", tx: tx.hash });
      refreshChain();
    } catch (e) {
      setStatus({ kind: "error", text: decodeError(e) });
    }
  };

  const registerCurrentModel = async () => {
    if (!quoteRes || !ensureWalletReady() || !provider) return;
    try {
      const signer = await provider.getSigner();
      const reg = new Contract(DEFAULT_CONTRACTS.registry, REGISTRY_ABI, signer);
      const tx = await reg.registerModel(quoteRes.model_version, quoteRes.model_hash, "bafybeigdyrzt5sfp7udm7hu76uh7y26nf3efuylqabf3oclgtqy55fbzdi");
      setStatus({ kind: "pending", text: "Реєстрація ML-моделі в ланцюгу...", tx: tx.hash });
      await tx.wait();
      setStatus({ kind: "confirmed", text: "Модель зареєстровано в FlightOracleRegistry!", tx: tx.hash });
      refreshBackend();
    } catch (e) {
      setStatus({ kind: "error", text: decodeError(e) });
    }
  };

  const activePolicies = useMemo(() => policies.filter((p) => p.state === "Active"), [policies]);
  const effectiveFlightId = selectedFlightId || quoteRes?.flight_id || activePolicies[activePolicies.length - 1]?.flightId || "";

  const submitOracleObservation = async () => {
    if (!ensureWalletReady() || !provider) return;
    if (!effectiveFlightId) {
      setStatus({ kind: "error", text: "Оберіть активний поліс або спочатку отримайте ML-котирування." });
      return;
    }
    if (!Number.isInteger(obsDelay) || obsDelay < 0 || obsDelay > 3000) {
      setStatus({ kind: "error", text: "Затримка має бути цілим числом від 0 до 3000 хв." });
      return;
    }
    const modelVer = quoteRes?.model_version || "v2.0.0-lgbm";
    const inputHash = quoteRes?.input_hash || effectiveFlightId;
    try {
      const signer = await provider.getSigner();
      const reg = new Contract(DEFAULT_CONTRACTS.registry, REGISTRY_ABI, signer);
      const tx = await reg.submitObservation(effectiveFlightId, obsDelay, modelVer, inputHash);
      setStatus({ kind: "pending", text: "Надсилання спостереження оракула...", tx: tx.hash });
      await tx.wait();
      await fetch(`${API_BASE}/api/oracle/observe`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ flight_id: effectiveFlightId, delay_min: obsDelay, input_hash: inputHash }),
      });
      setStatus({ kind: "confirmed", text: "Спостереження записано в блокчейн!", tx: tx.hash });
      refreshBackend();
    } catch (e) {
      setStatus({ kind: "error", text: decodeError(e) });
    }
  };

  const handleFileUpload = async (file: File | undefined) => {
    if (!file) return;
    const fd = new FormData();
    fd.append("file", file);
    const res = await fetch(`${API_BASE}/api/verify-integrity`, { method: "POST", body: fd });
    setIntegrityRes(await res.json());
  };

  return (
    <div className="container">
      <header>
        <div>
          <h1 style={{ margin: 0 }}>Parametric Flight Insurance (ЛР 3)</h1>
          <small>
            Мережа: {chainId === 11155111 ? "Sepolia (11155111)" : chainId ? `Chain ${chainId}` : "Не підключено"} | Пул: {poolAssets} ETH (Заблоковано: {poolLocked} ETH)
          </small>
        </div>
        <div className="row">
          {account && <button className="secondary" onClick={switchAccount}>Змінити акаунт</button>}
          <button onClick={connect}>{account ? `${account.slice(0, 6)}...${account.slice(-4)}` : "Підключити MetaMask"}</button>
        </div>
      </header>

      {status && (
        <div className={`status-box status-${status.kind}`}>
          <strong>{status.kind.toUpperCase()}:</strong> {status.text}{" "}
          {status.tx && (
            <a href={`https://sepolia.etherscan.io/tx/${status.tx}`} target="_blank" rel="noreferrer">
              Etherscan Tx
            </a>
          )}
        </div>
      )}

      <div className="tabs">
        <button className={`tab-btn ${tab === "client" ? "active" : ""}`} onClick={() => setTab("client")}>Клієнт та ML-рішення</button>
        <button className={`tab-btn ${tab === "lp_admin" ? "active" : ""}`} onClick={() => setTab("lp_admin")}>Інвестор (LP), Адмін та Оракул</button>
        <button className={`tab-btn ${tab === "audit" ? "active" : ""}`} onClick={() => setTab("audit")}>Аудит блокчейну та Цілісність</button>
      </div>

      {tab === "client" && (
        <>
          <div className="card">
            <h3>1. Параметри рейсу для ML-оцінки</h3>
            <div className="grid">
              <label>Рейс
                <input value={flightCode} maxLength={24} onChange={(e) => { setFlightCode(e.target.value); setFieldErrors((p) => ({ ...p, flightCode: "" })); }} />
                {fieldErrors.flightCode && <small style={{ color: "#dc2626" }}>{fieldErrors.flightCode}</small>}
              </label>
              <label>Аеропорт
                <select value={origin} onChange={(e) => setOrigin(e.target.value)}>
                  <option value="JFK">JFK</option><option value="LGA">LGA</option><option value="EWR">EWR</option>
                </select>
              </label>
              <label>Перевізник
                <input value={carrier} maxLength={3} onChange={(e) => { setCarrier(e.target.value); setFieldErrors((p) => ({ ...p, carrier: "" })); }} />
                {fieldErrors.carrier && <small style={{ color: "#dc2626" }}>{fieldErrors.carrier}</small>}
              </label>
              <label>Місяць
                <input type="number" min={1} max={12} value={month} onChange={(e) => { setMonth(Number(e.target.value)); setFieldErrors((p) => ({ ...p, month: "" })); }} />
                {fieldErrors.month && <small style={{ color: "#dc2626" }}>{fieldErrors.month}</small>}
              </label>
              <label>Година вильоту
                <input type="number" min={0} max={23} value={hour} onChange={(e) => { setHour(Number(e.target.value)); setFieldErrors((p) => ({ ...p, hour: "" })); }} />
                {fieldErrors.hour && <small style={{ color: "#dc2626" }}>{fieldErrors.hour}</small>}
              </label>
              <label>Дистанція (милі)
                <input type="number" min={51} max={6000} value={distance} onChange={(e) => { setDistance(Number(e.target.value)); setFieldErrors((p) => ({ ...p, distance: "" })); }} />
                {fieldErrors.distance && <small style={{ color: "#dc2626" }}>{fieldErrors.distance}</small>}
              </label>
              <label>Вітер (mph)
                <input type="number" min={0} max={100} value={windSpeed} onChange={(e) => { setWindSpeed(Number(e.target.value)); setFieldErrors((p) => ({ ...p, windSpeed: "" })); }} />
                {fieldErrors.windSpeed && <small style={{ color: "#dc2626" }}>{fieldErrors.windSpeed}</small>}
              </label>
              <label>Опади (in)
                <input type="number" min={0} max={10} step="0.05" value={precip} onChange={(e) => { setPrecip(Number(e.target.value)); setFieldErrors((p) => ({ ...p, precip: "" })); }} />
                {fieldErrors.precip && <small style={{ color: "#dc2626" }}>{fieldErrors.precip}</small>}
              </label>
              <label>Виплата (ETH)
                <input type="number" min={0.0001} max={10} step="0.001" value={payoutEth} onChange={(e) => { setPayoutEth(e.target.value); setFieldErrors((p) => ({ ...p, payoutEth: "" })); }} />
                {fieldErrors.payoutEth && <small style={{ color: "#dc2626" }}>{fieldErrors.payoutEth}</small>}
              </label>
            </div>
            <div className="row" style={{ marginTop: 12 }}>
              <button onClick={requestQuote}>Отримати ML-котирування</button>
              {quoteRes && <button className="success" onClick={buyPolicy}>Купити поліс ({formatEther(BigInt(quoteRes.quote.premium))} ETH)</button>}
            </div>
          </div>

          {quoteRes && (
            <div className="card">
              <h3>2. Екран рішення ML-моделі ({quoteRes.model_version})</h3>
              <p>
                <strong>Результат:</strong> <span className="badge">{quoteRes.confidence_label}</span>{" "}
                | <strong>Ймовірність затримки &gt;= 60 хв:</strong> {(quoteRes.probability * 100).toFixed(2)}%{" "}
                | <strong>Премія:</strong> {formatEther(BigInt(quoteRes.quote.premium))} ETH
              </p>
              <p className="mono"><strong>Model Hash:</strong> {quoteRes.model_hash} | <strong>Signer:</strong> {quoteRes.signer}</p>
              {lastBuyTx && (
                <p>Транзакція купівлі: <a href={`https://sepolia.etherscan.io/tx/${lastBuyTx}`} target="_blank" rel="noreferrer">{lastBuyTx}</a></p>
              )}
              <h4>Головні чинники впливу (локальне пояснення):</h4>
              <table>
                <thead><tr><th>Ознака</th><th>Значення</th><th>Вплив на ризик</th></tr></thead>
                <tbody>
                  {quoteRes.top_factors.map((f) => (
                    <tr key={f.feature}><td>{f.feature}</td><td>{String(f.value)}</td><td>{f.impact}</td></tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}

          <div className="card">
            <div className="row" style={{ justifyContent: "space-between" }}>
              <h3 style={{ margin: 0 }}>3. Поліси в блокчейні (PolicyManager)</h3>
              <button className="secondary" onClick={claimMyPayout}>Забрати виплату ({myPending} ETH)</button>
            </div>
            <table style={{ marginTop: 10 }}>
              <thead><tr><th>ID</th><th>Власник</th><th>Виплата</th><th>Премія</th><th>Статус</th><th>Flight ID</th><th>Дія</th></tr></thead>
              <tbody>
                {policies.map((p) => (
                  <tr key={p.id}>
                    <td>#{p.id}</td>
                    <td className="mono">{p.holder.slice(0, 8)}...</td>
                    <td>{p.payout} ETH</td>
                    <td>{p.premium} ETH</td>
                    <td><span className="badge">{p.state}</span></td>
                    <td className="mono">{p.flightId.slice(0, 14)}...</td>
                    <td>
                      {p.state === "Active" ? (
                        <button className="secondary" onClick={() => settlePolicyById(p.id)}>Розрахувати</button>
                      ) : (
                        "—"
                      )}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </>
      )}

      {tab === "lp_admin" && (
        <>
          <div className="card">
            <h3>Пул ліквідності (LP) — Ваші частки: {myShares}</h3>
            <div className="row">
              <input value={lpAmount} onChange={(e) => setLpAmount(e.target.value)} />
              <button onClick={depositLp}>Внести ліквідність (ETH)</button>
              <button className="secondary" onClick={withdrawLp}>Вивести ліквідність (частки)</button>
            </div>
          </div>

          <div className="card">
            <h3>Симулятор оракула (для тестування сценарію виплати)</h3>
            <p style={{ marginTop: 0, color: "#475569", fontSize: "0.9rem" }}>
              У продакшені фактичну затримку автоматично надсилає фоновий сервіс <code>OracleRelayer</code>. Тут можна зафіксувати тестову затримку для купленого поліса (≥ 60 хв — страховий випадок).
            </p>
            <div className="row">
              <label style={{ flex: 1, minWidth: 240 }}>
                Рейс / Активний поліс
                <select value={effectiveFlightId} onChange={(e) => setSelectedFlightId(e.target.value)}>
                  {activePolicies.map((p) => (
                    <option key={p.id} value={p.flightId}>
                      Поліс #{p.id} — {p.payout} ETH ({p.flightId.slice(0, 12)}...)
                    </option>
                  ))}
                  {quoteRes && !activePolicies.some((p) => p.flightId === quoteRes.flight_id) && (
                    <option value={quoteRes.flight_id}>
                      Поточне котирування {quoteRes.flight_code} ({quoteRes.flight_id.slice(0, 12)}...)
                    </option>
                  )}
                  {!effectiveFlightId && <option value="">Немає активних полісів</option>}
                </select>
              </label>
              <label>
                Затримка (хв)
                <input type="number" min={0} max={3000} style={{ width: 90 }} value={obsDelay} onChange={(e) => setObsDelay(Number(e.target.value))} />
              </label>
              <button className="success" onClick={submitOracleObservation} disabled={!effectiveFlightId}>Надіслати спостереження оракула</button>
            </div>
            <hr style={{ margin: "14px 0", border: "none", borderTop: "1px solid #e2e8f0" }} />
            <div className="row" style={{ justifyContent: "space-between", alignItems: "center" }}>
              <span style={{ color: "#475569", fontSize: "0.88rem" }}>
                <strong>Адміністрування моделі:</strong> реєстрація потрібна лише 1 раз для нової версії ML-артефакту.
              </span>
              <button className="secondary" onClick={registerCurrentModel} disabled={!quoteRes}>Зареєструвати нову модель у ланцюгу</button>
            </div>
          </div>

          <div className="card">
            <h3>Моніторинг дрейфу даних (PSI) та журнал оракула</h3>
            <div className="row" style={{ marginBottom: 10 }}>
              {Object.entries(driftData).map(([k, v]) => (
                <span key={k} className="badge">{k}: PSI={v}</span>
              ))}
            </div>
            <table>
              <thead><tr><th>Час</th><th>Подія</th><th>Деталі</th></tr></thead>
              <tbody>
                {oracleLogs.slice(0, 8).map((l) => (
                  <tr key={l.id}>
                    <td>{l.created_at.slice(11, 19)}</td>
                    <td><strong>{l.event_type}</strong></td>
                    <td className="mono">{JSON.stringify(l.details)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </>
      )}

      {tab === "audit" && (
        <>
          <div className="card">
            <h3>Перевірка цілісності позаланцюгового файлу (SHA-256)</h3>
            <p>Завантажте файл артефакту моделі (наприклад, <code>ml/artifacts/model_v2.joblib</code> або підмінений файл) для звірки з блокчейном:</p>
            <input type="file" onChange={(e) => handleFileUpload(e.target.files?.[0])} />
            {integrityRes && (
              <div className={`status-box ${integrityRes.integrity_valid ? "status-confirmed" : "status-error"}`} style={{ marginTop: 10 }}>
                <strong>Файл:</strong> {integrityRes.filename} ({integrityRes.size_bytes} B)<br />
                <span className="mono">Обчислено: {integrityRes.computed_sha256}</span><br />
                <span className="mono">Очікувано: {integrityRes.expected_sha256}</span><br />
                <strong>Результат:</strong> {integrityRes.integrity_valid ? "ЦІЛІСНІСТЬ ПІДТВЕРДЖЕНО" : "ФАЙЛ ПІДМІНЕНО / НЕ ЗБІГАЄТЬСЯ"}
              </div>
            )}
          </div>

          <div className="card">
            <h3>Аудит рішень і версій моделей (прочитано з FlightOracleRegistry)</h3>
            <p>Джерело: <strong>{auditData?.source || "..."}</strong> | Контракт: <span className="mono">{DEFAULT_CONTRACTS.registry}</span></p>
            <table>
              <thead><tr><th>Подія</th><th>Блок</th><th>Tx Hash</th><th>Деталі</th></tr></thead>
              <tbody>
                {(auditData?.onchain_events || []).map((ev: any, idx: number) => (
                  <tr key={idx}>
                    <td><span className="badge">{ev.type}</span></td>
                    <td>{ev.block}</td>
                    <td className="mono"><a href={`https://sepolia.etherscan.io/tx/${ev.tx_hash}`} target="_blank" rel="noreferrer">{ev.tx_hash.slice(0, 14)}...</a></td>
                    <td className="mono">{ev.version || `delay=${ev.delay_min}m (${ev.model_version})`}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </>
      )}
    </div>
  );
}
