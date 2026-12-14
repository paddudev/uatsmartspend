import { useEffect, useMemo, useState } from "react";
import { Link as RouterLink } from "react-router-dom";
import {
  Alert,
  Box,
  Button,
  CircularProgress,
  InputAdornment,
  Link,
  MenuItem,
  Paper,
  Slider,
  Stack,
  Tab,
  Tabs,
  TextField,
  Typography,
  alpha,
  useTheme,
} from "@mui/material";
import RefreshIcon from "@mui/icons-material/Refresh";
import SearchIcon from "@mui/icons-material/Search";
import { getMarketStatus, listSignals, requestRefresh } from "../api/markets";
import { useAuth } from "../auth/AuthContext";
import { hasCapability } from "../navConfig";
import { useNotification } from "../notifications/NotificationContext";
import MarketDisclaimer from "../components/MarketDisclaimer";
import { matchesSearch } from "../utils/listFilters";
import { TIMEFRAMES, formatDateTime, formatPercent, formatPrice, sentimentLabel, tradeNote } from "../utils/marketFormat";

// Layout follows Wireframe/SmartSpend Market Signal Wireframe.html.
const CARDS_PER_ROW = 5;

const SIDE_COLORS = {
  BUY: { badge: "#1565c0", accent: "#1976d2" },
  SHORT: { badge: "#b5541b", accent: "#e07a2f" },
};

const TIMEFRAME_LABEL = Object.fromEntries(TIMEFRAMES.map((tf) => [tf.value, tf.label]));
const BAR_UNIT = { hourly: "hours", daily: "trading days", weekly: "weeks" };

function formatSignedPrice(value) {
  return `${value > 0 ? "+" : value < 0 ? "−" : ""}${formatPrice(Math.abs(value))}`;
}

function errorText(err) {
  return err.response?.data?.detail || err.message;
}

function signedR(value) {
  return `${value >= 0 ? "+" : "−"}${Math.abs(value).toFixed(2)} R`;
}

// "Daily model back-test · BUY strong calls won 41% (break-even 30%) · SHORT: no reliable edge …"
function backtestSummary(metrics, timeframe) {
  if (!metrics?.buy?.table) return null;
  const side = (name, label) => {
    const m = metrics[name];
    if (m.threshold == null) return `${label}: no cut-off reached the win-rate bar, so watchlist only`;
    return `${label} strong calls won ${formatPercent(m.win_rate)} (break-even ${formatPercent(m.break_even_win_rate)}, ${signedR(m.avg_r)} a trade, ${m.signals.toLocaleString("en-IN")} test calls)`;
  };
  return `${TIMEFRAME_LABEL[timeframe]} model back-test · ${side("buy", "BUY")} · ${side("short", "SHORT")}`;
}

// Median trading days from entry to target over the winning back-test trades like this card.
function daysToWin(days) {
  if (days == null) return null;
  if (days < 1) return "Same trading day";
  const n = Math.round(days);
  return `~${n} trading ${n === 1 ? "day" : "days"}`;
}

// The card's "Back-test" line: how similar trades did on data the model never saw.
function cardBacktest(signal) {
  const tf = signal.timeframe;
  if (signal.model !== "ml") return "Rule-based score: the ML model for this timeframe isn't trained yet.";
  const record =
    signal.backtest_calls != null && signal.backtest_win_rate != null
      ? `won ${formatPercent(signal.backtest_win_rate)} of ${signal.backtest_calls.toLocaleString("en-IN")} similar test trades (${signedR(signal.backtest_avg_r)} a trade) vs ${formatPercent(signal.base_win_rate)} for every setup`
      : null;
  if (signal.threshold == null) {
    return `${TIMEFRAME_LABEL[tf]} ${signal.action} model shows no reliable edge yet, so it stays on the watchlist${record ? ` (similar setups ${record})` : ""}.`;
  }
  if (!record) return "The model's win probability for this setup is below every back-tested cut-off, so there's no track record for it.";
  return `Similar ${tf} setups ${record}${signal.tier === "watchlist" ? ", below the strong-signal bar" : ""}.`;
}

function StatusBox({ timeframe, lastRun, modelInfo, anyStale, usingRules }) {
  const scan = lastRun
    ? `Last ${timeframe} scan: ${formatDateTime(lastRun.finished_at)} (${lastRun.status})`
    : `Last ${timeframe} scan: not run yet`;
  const trained = modelInfo ? `Model trained ${formatDateTime(modelInfo.trained_at)}` : "Model not trained yet";
  const backtest = backtestSummary(modelInfo?.metrics, timeframe);
  const failed = lastRun?.status === "failed";
  return (
    <Alert severity={failed || anyStale ? "warning" : "info"}>
      <Typography variant="body2">
        <strong>{scan}</strong> · {trained}
        {modelInfo && (
          <>
            {" · "}
            <Link component={RouterLink} to={`/app/markets/performance?timeframe=${timeframe}`} underline="always" sx={{ fontWeight: 600 }}>
              Performance
            </Link>
          </>
        )}
      </Typography>
      {backtest && (
        <Typography variant="body2">
          {backtest}
        </Typography>
      )}
      {failed && (
        <Typography variant="body2">
          The last scan failed: {lastRun.error}
        </Typography>
      )}
      {anyStale && (
        <Typography variant="body2">
          Price data could not be refreshed, so these cards are from an earlier scan.
        </Typography>
      )}
      {usingRules && (
        <Typography variant="body2">
          The {timeframe} ML model isn&apos;t trained yet, so these cards use rule-based scoring.
        </Typography>
      )}
    </Alert>
  );
}

// One line of card text cut with an ellipsis when too long: hover shows the whole text as a
// tooltip, a click expands it to wrap over several lines, another click shortens it again.
function ExpandableLine({ text, sx, children }) {
  const [expanded, setExpanded] = useState(false);
  return (
    <Box
      component="button"
      type="button"
      title={text}
      aria-expanded={expanded}
      onClick={() => setExpanded((v) => !v)}
      sx={{
        display: "block",
        width: "100%",
        p: 0,
        border: 0,
        bgcolor: "transparent",
        font: "inherit",
        textAlign: "left",
        cursor: "pointer",
        ...sx,
        ...(expanded
          ? { whiteSpace: "normal", overflowWrap: "anywhere" }
          : { whiteSpace: "nowrap", overflow: "hidden", textOverflow: "ellipsis" }),
      }}
    >
      {children}
    </Box>
  );
}

function SignalCard({ signal }) {
  const theme = useTheme();
  const [open, setOpen] = useState(false);
  const { instrument } = signal;
  const watchlist = signal.tier === "watchlist";
  const colors = SIDE_COLORS[signal.action];
  const accent = watchlist ? theme.palette.text.disabled : colors.accent;
  const score = Math.round(signal.confidence * 100);
  const note = tradeNote(signal);
  const sentiment = sentimentLabel(signal.sentiment);
  const assetLabel = instrument.asset_type === "commodity" ? "Commodity" : "Stock";
  const showSector = instrument.sector && instrument.sector !== "Commodity";
  const detailLine = `${instrument.symbol} · ${assetLabel}${showSector ? ` · ${instrument.sector}` : ""}`;
  const subtle = theme.palette.mode === "dark" ? alpha(theme.palette.common.white, 0.04) : "#f6f7f9";

  return (
    <Box
      component="article"
      sx={{
        bgcolor: "background.paper",
        border: 1,
        borderColor: "shell.border",
        borderLeft: `4px solid ${accent}`,
        borderRadius: "12px",
        p: 1.75,
        display: "flex",
        flexDirection: "column",
        gap: 1.25,
        minWidth: 0,
        opacity: signal.expired || signal.is_stale ? 0.65 : 1,
      }}
    >
      <Stack direction="row" alignItems="center" justifyContent="space-between" spacing={1}>
        <Box
          component="span"
          sx={{ fontVariantNumeric: "tabular-nums", fontSize: 10, fontWeight: 500, color: "#fff", bgcolor: colors.badge, px: 1, py: 0.375, borderRadius: "5px" }}
        >
          {signal.action}
        </Box>
        <Stack direction="row" alignItems="center" spacing={0.75} title="Model score: win probability, adjusted by fundamentals and news">
          <Box sx={{ width: 40, height: 4, borderRadius: 2, bgcolor: subtle, overflow: "hidden" }} aria-hidden="true">
            <Box sx={{ height: "100%", width: `${score}%`, bgcolor: accent }} />
          </Box>
          <Typography component="span" sx={{ fontSize: 13, fontWeight: 700 }}>
            {score}%
          </Typography>
        </Stack>
      </Stack>

      <Box sx={{ minWidth: 0 }}>
        <ExpandableLine text={instrument.name} sx={{ fontSize: 13, fontWeight: 600, lineHeight: 1.25, color: "text.primary" }}>
          {instrument.name}
        </ExpandableLine>
        <ExpandableLine text={detailLine} sx={{ fontSize: 11, lineHeight: 1.5, color: "text.secondary", mt: 0.25 }}>
          <Box component="span" sx={{ fontWeight: 600 }}>
            {instrument.symbol}
          </Box>
          {detailLine.slice(instrument.symbol.length)}
        </ExpandableLine>
      </Box>

      <Box
        component="dl"
        sx={{ m: 0, display: "grid", gridTemplateColumns: "repeat(2, minmax(0, 1fr))", gap: "8px 6px", p: 1.25, bgcolor: subtle, borderRadius: "8px" }}
      >
        {[
          ["Entry", formatPrice(signal.entry)],
          ["Stop loss", formatPrice(signal.stop_loss)],
          ["Target", formatPrice(signal.target)],
          ["Risk : reward", `1 : ${signal.risk_reward.toFixed(1)}`],
        ].map(([label, value]) => (
          <Box key={label} sx={{ minWidth: 0 }}>
            <Typography component="dt" sx={{ fontSize: 10, color: "text.secondary" }}>
              {label}
            </Typography>
            <Typography component="dd" sx={{ m: 0, mt: 0.25, fontVariantNumeric: "tabular-nums", fontSize: 12, fontWeight: 500 }} noWrap>
              {value}
            </Typography>
          </Box>
        ))}
      </Box>

      {daysToWin(signal.backtest_days_to_win) && (
        <Typography sx={{ fontSize: 11, fontWeight: 600 }}>{daysToWin(signal.backtest_days_to_win)}</Typography>
      )}

      <Button
        size="small"
        onClick={() => setOpen((o) => !o)}
        aria-expanded={open}
        sx={{ alignSelf: "flex-start", p: 0.5, minWidth: 0, textTransform: "none", fontWeight: 600, fontSize: 12 }}
      >
        {open ? "Less −" : "More +"}
      </Button>

      {open && (
        <Stack spacing={1.25}>
          <Box>
            <Typography sx={{ fontSize: 12, fontWeight: 600 }}>Back-test</Typography>
            <Typography sx={{ fontSize: 12, lineHeight: 1.5, color: "text.secondary" }}>{cardBacktest(signal)}</Typography>
          </Box>
          {signal.expected_r != null && (
            <Box>
              <Typography sx={{ fontSize: 12, fontWeight: 600 }}>Expected profit</Typography>
              <Typography sx={{ fontSize: 12, lineHeight: 1.5, color: "text.secondary" }}>
                {signedR(signal.expected_r)} a trade
                {signal.expected_profit != null && ` (${formatSignedPrice(signal.expected_profit)} a share)`}, from the profit model
              </Typography>
            </Box>
          )}
          {signal.hold_bars != null && (
            <Typography sx={{ fontSize: 12, color: "text.secondary" }}>
              Hold up to {signal.hold_bars} {BAR_UNIT[signal.timeframe]}; exit at the stop or target, whichever comes first.
            </Typography>
          )}
          <Box>
            <Typography sx={{ fontSize: 12, fontWeight: 600, mb: 0.5 }}>Technical analysis</Typography>
            <Box component="ul" sx={{ m: 0, pl: 2.25, fontSize: 12, lineHeight: 1.5, color: "text.secondary" }}>
              {signal.reasons.map((reason) => (
                <li key={reason}>{reason}</li>
              ))}
            </Box>
          </Box>
          {(note || sentiment) && (
            <Typography sx={{ fontSize: 12, color: "text.secondary" }}>
              {[note, sentiment?.label].filter(Boolean).join(" · ")}
            </Typography>
          )}
          <Link component={RouterLink} to={`/app/markets/signals/${signal.id}`} underline="hover" sx={{ fontSize: 12, fontWeight: 600 }}>
            Chart and full analysis →
          </Link>
        </Stack>
      )}

      <Stack
        direction="row"
        flexWrap="wrap"
        justifyContent="space-between"
        alignItems="center"
        sx={{ gap: "4px 12px", pt: 1.25, borderTop: 1, borderColor: "shell.border", fontSize: 11, color: "text.secondary" }}
      >
        <span>
          {signal.expired ? "Expired · " : signal.is_stale ? "Stale · " : ""}Generated {formatDateTime(signal.generated_at)}
        </span>
      </Stack>
    </Box>
  );
}

function SignalSection({ title, hint, dot, signals, emptyText }) {
  const [showAll, setShowAll] = useState(false);
  const shown = showAll ? signals : signals.slice(0, CARDS_PER_ROW);
  const more = signals.length - CARDS_PER_ROW;

  return (
    <Stack component="section" spacing={1.75} sx={{ minWidth: 0 }}>
      <Stack direction="row" alignItems="center" spacing={1.25} flexWrap="wrap" useFlexGap>
        <Box sx={{ width: 10, height: 10, borderRadius: "50%", bgcolor: dot }} aria-hidden="true" />
        <Typography variant="h6" component="h2">
          {title}
        </Typography>
        <Box component="span" sx={{ fontVariantNumeric: "tabular-nums", fontSize: 12, bgcolor: "action.hover", px: 1, py: 0.25, borderRadius: 999 }}>
          {signals.length}
        </Box>
        <Typography component="span" variant="body2" color="text.secondary">
          {hint}
        </Typography>
      </Stack>

      {signals.length === 0 ? (
        <Box
          sx={{ p: 3.5, textAlign: "center", border: "1px dashed", borderColor: "shell.border", borderRadius: "12px", fontSize: 14, color: "text.secondary" }}
        >
          {emptyText}
        </Box>
      ) : (
        <Box
          sx={{
            display: "grid",
            gap: 1.75,
            alignItems: "start",
            gridTemplateColumns: {
              xs: "minmax(0, 1fr)",
              sm: "repeat(2, minmax(0, 1fr))",
              md: "repeat(3, minmax(0, 1fr))",
              lg: `repeat(${CARDS_PER_ROW}, minmax(0, 1fr))`,
            },
          }}
        >
          {shown.map((signal) => (
            <SignalCard key={signal.id} signal={signal} />
          ))}
        </Box>
      )}

      {more > 0 && (
        <Button variant="outlined" onClick={() => setShowAll((s) => !s)} aria-expanded={showAll} sx={{ alignSelf: "center" }}>
          {showAll ? "Show less −" : `Show ${more} more +`}
        </Button>
      )}
    </Stack>
  );
}

export default function MarketSignals() {
  const theme = useTheme();
  const { user } = useAuth();
  const { notifySuccess } = useNotification();
  const [timeframe, setTimeframe] = useState("daily");
  // Results are stored with the timeframe they belong to, so switching tabs shows a spinner
  // until that tab's data arrives instead of the previous tab's cards.
  const [result, setResult] = useState({ timeframe: null, signals: [], error: "" });
  const [status, setStatus] = useState(null);
  const [action, setAction] = useState("all");
  const [assetType, setAssetType] = useState("all");
  const [sector, setSector] = useState("all");
  const [confidence, setConfidence] = useState([0, 100]);
  const [search, setSearch] = useState("");
  const [refreshing, setRefreshing] = useState(false);
  const canManage = hasCapability(user, "manage_market_signals");

  useEffect(() => {
    let cancelled = false;
    listSignals(timeframe)
      .then((signals) => !cancelled && setResult({ timeframe, signals, error: "" }))
      .catch((err) => !cancelled && setResult({ timeframe, signals: [], error: errorText(err) }));
    getMarketStatus()
      .then((s) => !cancelled && setStatus(s))
      .catch(() => {});
    return () => {
      cancelled = true;
    };
  }, [timeframe]);

  const loading = result.timeframe !== timeframe;
  const sectorOptions = useMemo(
    () => [...new Set(result.signals.map((s) => s.instrument.sector).filter(Boolean))].sort(),
    [result.signals]
  );

  const visible = useMemo(() => {
    const [lo, hi] = confidence;
    return result.signals.filter((s) => {
      const score = Math.round(s.confidence * 100);
      return (
        (action === "all" || s.action === action) &&
        (assetType === "all" || s.instrument.asset_type === assetType) &&
        (sector === "all" || s.instrument.sector === sector) &&
        score >= lo &&
        score <= hi &&
        (matchesSearch(s.instrument.symbol, search) || matchesSearch(s.instrument.name, search))
      );
    });
  }, [result.signals, action, assetType, sector, confidence, search]);

  const lastRun = status?.last_runs?.[`scan_${timeframe}`];
  const modelInfo = status?.models?.[timeframe];
  const usingRules = result.signals.length > 0 && result.signals[0].model === "rules";
  const anyStale = result.signals.some((s) => s.is_stale);
  const timeframeWord = TIMEFRAME_LABEL[timeframe].toLowerCase();

  async function handleRefresh() {
    setRefreshing(true);
    try {
      const res = await requestRefresh(`scan_${timeframe}`, user.id);
      notifySuccess(res.message);
    } catch (err) {
      setResult((r) => ({ ...r, error: errorText(err) }));
    } finally {
      setRefreshing(false);
    }
  }

  return (
    <Stack spacing={2.5}>
      <Stack direction="row" flexWrap="wrap" alignItems="center" justifyContent="space-between" useFlexGap spacing={2} sx={{ width: "100%" }}>
        <Typography variant="h4" component="h1">
          Market Signal
        </Typography>
        {canManage && (
          <Button variant="contained" startIcon={<RefreshIcon />} onClick={handleRefresh} disabled={refreshing} sx={{ ml: "auto" }}>
            {refreshing ? `Running ${timeframeWord} scan…` : `Re-run ${timeframeWord} scan`}
          </Button>
        )}
      </Stack>

      <Tabs value={timeframe} onChange={(_, v) => setTimeframe(v)} sx={{ borderBottom: 1, borderColor: "shell.border" }}>
        {TIMEFRAMES.map((tf) => (
          <Tab key={tf.value} value={tf.value} label={tf.label} />
        ))}
      </Tabs>

      <StatusBox timeframe={timeframe} lastRun={lastRun} modelInfo={modelInfo} anyStale={anyStale} usingRules={usingRules} />

      <Paper sx={{ p: 2.5 }}>
        <Stack direction="row" useFlexGap spacing={2} sx={{ flexWrap: "wrap", alignItems: "center" }}>
          <TextField select label="Transaction" value={action} onChange={(e) => setAction(e.target.value)} sx={{ flex: "1 1 140px" }}>
            <MenuItem value="all">All</MenuItem>
            <MenuItem value="BUY">Buy</MenuItem>
            <MenuItem value="SHORT">Short</MenuItem>
          </TextField>
          <TextField select label="Asset type" value={assetType} onChange={(e) => setAssetType(e.target.value)} sx={{ flex: "1 1 140px" }}>
            <MenuItem value="all">All</MenuItem>
            <MenuItem value="stock">Stock</MenuItem>
            <MenuItem value="commodity">Commodity</MenuItem>
          </TextField>
          <TextField select label="Sector" value={sector} onChange={(e) => setSector(e.target.value)} sx={{ flex: "1 1 160px" }}>
            <MenuItem value="all">All sectors</MenuItem>
            {sectorOptions.map((s) => (
              <MenuItem key={s} value={s}>
                {s}
              </MenuItem>
            ))}
          </TextField>
          <Box sx={{ flex: "1 1 220px", minWidth: 0, px: 1 }}>
            <Typography variant="body2" color="text.secondary">
              Confidence range: {confidence[0]}% – {confidence[1]}%
            </Typography>
            <Slider
              value={confidence}
              onChange={(_, v) => setConfidence(v)}
              min={0}
              max={100}
              step={5}
              disableSwap
              getAriaLabel={(i) => (i === 0 ? "Minimum confidence" : "Maximum confidence")}
            />
          </Box>
          <TextField
            label="Search signal"
            type="search"
            placeholder="Name or ticker, e.g. TATAMOTORS"
            value={search}
            onChange={(e) => setSearch(e.target.value)}
            sx={{ flex: "2 1 220px" }}
            slotProps={{
              inputLabel: { shrink: true },
              input: { startAdornment: <InputAdornment position="start"><SearchIcon fontSize="small" /></InputAdornment> },
            }}
          />
        </Stack>
      </Paper>

      {result.error && <Alert severity="error">{result.error}</Alert>}
      {loading ? (
        <Box sx={{ display: "flex", justifyContent: "center", py: 6 }}>
          <CircularProgress />
        </Box>
      ) : (
        <Stack spacing={3.5} key={timeframe}>
          <SignalSection
            title="Strong signals"
            hint="trade-ready, model edge confirmed"
            dot={theme.palette.primary.main}
            signals={visible.filter((s) => s.tier !== "watchlist")}
            emptyText={
              result.signals.some((s) => s.tier !== "watchlist")
                ? "No signals match these filters."
                : "No setup passed the proven cut-off in this scan. Strong signals are rare by design."
            }
          />
          <SignalSection
            title="Watchlist"
            hint="monitor, no proven edge yet"
            dot={theme.palette.text.disabled}
            signals={visible.filter((s) => s.tier === "watchlist")}
            emptyText="No signals match these filters."
          />
        </Stack>
      )}

      <MarketDisclaimer />
    </Stack>
  );
}
