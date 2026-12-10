import { useEffect, useMemo, useState } from "react";
import { useNavigate, useParams } from "react-router-dom";
import {
  Alert,
  Box,
  Button,
  Chip,
  CircularProgress,
  Link,
  Paper,
  Stack,
  Table,
  TableBody,
  TableCell,
  TableRow,
  Typography,
  useTheme,
} from "@mui/material";
import ArrowBackIcon from "@mui/icons-material/ArrowBack";
import {
  Bar,
  CartesianGrid,
  ComposedChart,
  Line,
  LineChart,
  ReferenceLine,
  ResponsiveContainer,
  Tooltip,
  XAxis,
  YAxis,
} from "recharts";
import { getChart, getSignal } from "../api/markets";
import MarketDisclaimer from "../components/MarketDisclaimer";
import {
  actionColor,
  formatDateTime,
  formatPercent,
  formatPrice,
  sentimentLabel,
  tradeNote,
} from "../utils/marketFormat";

function tickLabel(iso, timeframe) {
  const d = new Date(iso);
  return timeframe === "hourly"
    ? d.toLocaleString("en-IN", { day: "2-digit", month: "short", hour: "2-digit" })
    : d.toLocaleDateString("en-IN", { day: "2-digit", month: "short", year: "2-digit" });
}

function Section({ title, children }) {
  return (
    <Paper sx={{ p: 2.5 }}>
      <Typography variant="h6" gutterBottom>
        {title}
      </Typography>
      {children}
    </Paper>
  );
}

function PriceChart({ chart, signal }) {
  const theme = useTheme();
  const { bars, levels, window, timeframe } = chart;
  const windowStart = bars[Math.max(0, bars.length - window)]?.t;
  const lastT = bars[bars.length - 1]?.t;
  const channel = levels.channel;
  const prices = bars.flatMap((b) => [b.low, b.high]).filter((v) => v != null);
  const domain = [Math.min(...prices, signal.stop_loss) * 0.98, Math.max(...prices, signal.target) * 1.02];

  return (
    <ResponsiveContainer width="100%" height={380}>
      <ComposedChart data={bars} margin={{ top: 10, right: 70, left: 10, bottom: 0 }}>
        <CartesianGrid strokeDasharray="3 3" stroke={theme.palette.shell.border} />
        <XAxis dataKey="t" tickFormatter={(t) => tickLabel(t, timeframe)} minTickGap={40} fontSize={11} />
        <YAxis domain={domain} tickFormatter={(v) => Math.round(v).toLocaleString("en-IN")} fontSize={11} width={70} />
        <Tooltip
          labelFormatter={(t) => formatDateTime(t)}
          formatter={(value, name) => [value == null ? "—" : formatPrice(value), name]}
        />
        <Line dataKey="bb_upper" name="Bollinger upper" stroke={theme.palette.text.disabled} strokeDasharray="4 3" dot={false} strokeWidth={1} />
        <Line dataKey="bb_lower" name="Bollinger lower" stroke={theme.palette.text.disabled} strokeDasharray="4 3" dot={false} strokeWidth={1} />
        <Line dataKey="sma200" name="200 DMA" stroke="#8e24aa" dot={false} strokeWidth={1.25} />
        <Line dataKey="sma50" name="50 DMA" stroke="#fb8c00" dot={false} strokeWidth={1.25} />
        <Line dataKey="sma20" name="20 DMA" stroke="#26a69a" dot={false} strokeWidth={1.25} />
        <Line dataKey="close" name="Close" stroke={theme.palette.primary.main} dot={false} strokeWidth={2} />

        {(levels.support || []).map((y) => (
          <ReferenceLine key={`s${y}`} y={y} stroke={theme.palette.success.main} strokeDasharray="2 2" label={{ value: "S", position: "right", fontSize: 10 }} />
        ))}
        {(levels.resistance || []).map((y) => (
          <ReferenceLine key={`r${y}`} y={y} stroke={theme.palette.error.main} strokeDasharray="2 2" label={{ value: "R", position: "right", fontSize: 10 }} />
        ))}
        {Object.entries(levels.fibonacci || {}).map(([ratio, y]) => (
          <ReferenceLine key={ratio} y={y} stroke={theme.palette.text.secondary} strokeOpacity={0.5} strokeDasharray="1 4" label={{ value: `Fib ${ratio}`, position: "right", fontSize: 10 }} />
        ))}
        {channel && windowStart && (
          <>
            <ReferenceLine segment={[{ x: windowStart, y: channel.upper[0] }, { x: lastT, y: channel.upper[1] }]} stroke="#5c6bc0" ifOverflow="hidden" />
            <ReferenceLine segment={[{ x: windowStart, y: channel.lower[0] }, { x: lastT, y: channel.lower[1] }]} stroke="#5c6bc0" ifOverflow="hidden" />
          </>
        )}
        <ReferenceLine y={signal.entry} stroke={theme.palette.primary.main} label={{ value: "Entry", position: "right", fontSize: 11 }} />
        <ReferenceLine y={signal.stop_loss} stroke={theme.palette.error.main} strokeWidth={1.5} label={{ value: "Stop", position: "right", fontSize: 11 }} />
        <ReferenceLine y={signal.target} stroke={theme.palette.success.main} strokeWidth={1.5} label={{ value: "Target", position: "right", fontSize: 11 }} />
      </ComposedChart>
    </ResponsiveContainer>
  );
}

function IndicatorCharts({ chart }) {
  const theme = useTheme();
  const { bars, timeframe } = chart;
  return (
    <Box sx={{ display: "grid", gridTemplateColumns: { xs: "1fr", md: "1fr 1fr" }, gap: 2 }}>
      <Box>
        <Typography variant="subtitle2">Volume</Typography>
        <ResponsiveContainer width="100%" height={140}>
          <ComposedChart data={bars}>
            <XAxis dataKey="t" hide />
            <YAxis hide />
            <Tooltip labelFormatter={(t) => tickLabel(t, timeframe)} formatter={(v) => [Number(v).toLocaleString("en-IN"), "Volume"]} />
            <Bar dataKey="volume" fill={theme.palette.primary.light} />
          </ComposedChart>
        </ResponsiveContainer>
      </Box>
      <Box>
        <Typography variant="subtitle2">RSI (14)</Typography>
        <ResponsiveContainer width="100%" height={140}>
          <LineChart data={bars}>
            <XAxis dataKey="t" hide />
            <YAxis domain={[0, 100]} ticks={[30, 55, 70]} fontSize={10} width={28} />
            <Tooltip labelFormatter={(t) => tickLabel(t, timeframe)} formatter={(v) => [v?.toFixed(1), "RSI"]} />
            <ReferenceLine y={70} stroke={theme.palette.error.main} strokeDasharray="3 3" />
            <ReferenceLine y={30} stroke={theme.palette.success.main} strokeDasharray="3 3" />
            <Line dataKey="rsi" stroke="#7e57c2" dot={false} />
          </LineChart>
        </ResponsiveContainer>
      </Box>
    </Box>
  );
}

const TECHNICAL_ROWS = [
  ["close", "Close", formatPrice],
  ["sma20", "20 DMA", formatPrice],
  ["sma50", "50 DMA", formatPrice],
  ["sma200", "200 DMA", formatPrice],
  ["rsi", "RSI (14)", (v) => v?.toFixed(1) ?? "—"],
  ["macd", "MACD", (v) => v?.toFixed(2) ?? "—"],
  ["macd_signal", "MACD signal", (v) => v?.toFixed(2) ?? "—"],
  ["bb_upper", "Bollinger upper", formatPrice],
  ["bb_lower", "Bollinger lower", formatPrice],
  ["atr", "ATR (14)", formatPrice],
  ["vol_ratio", "Volume vs 20-bar avg", (v) => (v == null ? "—" : `${v.toFixed(2)}×`)],
];

const FUNDAMENTAL_ROWS = [
  ["revenue_growth_yoy", "Revenue growth (YoY)", (v) => formatPercent(v, { signed: true })],
  ["profit_growth_yoy", "Profit growth (YoY)", (v) => formatPercent(v, { signed: true })],
  ["roe", "Return on equity", (v) => formatPercent(v, { digits: 1 })],
  ["debt_to_equity", "Debt to equity", (v) => v?.toFixed(2) ?? "—"],
  ["pe", "P/E", (v) => v?.toFixed(1) ?? "—"],
  ["sector_pe", "Sector median P/E", (v) => v?.toFixed(1) ?? "—"],
  ["latest_quarter", "Latest quarter", (v) => v ?? "—"],
];

function KeyValueTable({ rows, values }) {
  return (
    <Table size="small">
      <TableBody>
        {rows.map(([key, label, fmt]) => (
          <TableRow key={key}>
            <TableCell sx={{ color: "text.secondary", pl: 0 }}>{label}</TableCell>
            <TableCell align="right" sx={{ fontFamily: "'IBM Plex Mono', monospace", pr: 0 }}>
              {fmt(values?.[key])}
            </TableCell>
          </TableRow>
        ))}
      </TableBody>
    </Table>
  );
}

export default function MarketSignalView() {
  const { signalId } = useParams();
  const navigate = useNavigate();
  const [signal, setSignal] = useState(null);
  const [chart, setChart] = useState(null);
  const [error, setError] = useState("");

  useEffect(() => {
    let cancelled = false;
    getSignal(signalId)
      .then((s) => {
        if (cancelled) return;
        setSignal(s);
        return getChart(s.instrument.id, s.timeframe).then((c) => !cancelled && setChart(c));
      })
      .catch((err) => !cancelled && setError(err.response?.data?.detail || err.message));
    return () => {
      cancelled = true;
    };
  }, [signalId]);

  const patterns = useMemo(() => signal?.technicals?.patterns || [], [signal]);

  if (error) return <Alert severity="error">{error}</Alert>;
  if (!signal) {
    return (
      <Box sx={{ display: "flex", justifyContent: "center", py: 6 }}>
        <CircularProgress />
      </Box>
    );
  }

  const { instrument, fundamentals } = signal;
  const sentiment = sentimentLabel(fundamentals?.sentiment);
  const note = tradeNote(signal);

  return (
    <Stack spacing={2.5}>
      <Box>
        <Button startIcon={<ArrowBackIcon />} onClick={() => navigate("/app/markets/signals")}>
          All signals
        </Button>
      </Box>

      <Stack direction={{ xs: "column", sm: "row" }} justifyContent="space-between" spacing={1}>
        <Box>
          <Typography variant="h4">
            {instrument.symbol}{" "}
            <Chip label={signal.action} color={actionColor(signal.action)} sx={{ fontWeight: 700, verticalAlign: "middle" }} />
          </Typography>
          <Typography color="text.secondary">
            {instrument.name} · {instrument.exchange}
            {instrument.sector ? ` · ${instrument.sector}` : ""} · {signal.timeframe} timeframe
          </Typography>
        </Box>
        <Stack direction="row" spacing={1} alignItems="center" flexWrap="wrap" useFlexGap>
          {note && <Chip color="warning" variant="outlined" label={note} />}
          {sentiment && <Chip color={sentiment.color} variant="outlined" label={sentiment.label} />}
          {signal.tier === "watchlist" && <Chip label="Watchlist" />}
          <Chip variant="outlined" label={`${signal.tier === "watchlist" ? "Model score" : "Confidence"} ${formatPercent(signal.confidence)}`} />
        </Stack>
      </Stack>

      {signal.tier === "watchlist" && (
        <Alert severity="info">
          Watchlist idea: the model leans this way and the patterns below support it, but this score is below the level
          where the back-test showed a reliable edge. Treat it as research, not a trade signal.
        </Alert>
      )}
      {(signal.expired || signal.is_stale) && (
        <Alert severity="warning">
          {signal.is_stale ? "This suggestion is from an earlier scan; price data could not be refreshed." : "This suggestion has expired. Wait for the next scan."}
        </Alert>
      )}

      <Paper sx={{ p: 2.5 }}>
        <Box sx={{ display: "grid", gridTemplateColumns: { xs: "repeat(2, 1fr)", md: "repeat(4, 1fr)", lg: "repeat(7, 1fr)" }, gap: 2 }}>
          {[
            ["Entry", formatPrice(signal.entry)],
            ["Stop-loss", formatPrice(signal.stop_loss)],
            ["Target", formatPrice(signal.target)],
            ["Risk : reward", `1 : ${signal.risk_reward.toFixed(1)}`],
            ["Technical score", formatPercent(signal.technical_score)],
            ["Fundamental score", formatPercent(signal.fundamental_score)],
            ["Back-test hit rate", signal.backtest_precision == null ? "—" : `${formatPercent(signal.backtest_precision)} (chance ${formatPercent(signal.base_rate)})`],
          ].map(([label, value]) => (
            <Box key={label}>
              <Typography variant="caption" color="text.secondary">
                {label}
              </Typography>
              <Typography variant="h6" sx={{ fontFamily: "'IBM Plex Mono', monospace", fontSize: "1.05rem" }}>
                {value}
              </Typography>
            </Box>
          ))}
        </Box>
        <Typography variant="caption" color="text.secondary">
          Based on the bar of {formatDateTime(signal.bar_time)} · generated {formatDateTime(signal.generated_at)} · valid until{" "}
          {formatDateTime(signal.valid_until)} · {signal.model === "ml" ? "ML model" : "rule-based scoring"}
        </Typography>
      </Paper>

      <Section title="Price chart">
        {chart ? (
          <>
            <PriceChart chart={chart} signal={signal} />
            <Typography variant="caption" color="text.secondary">
              Lines: 20/50/200 DMA, dashed Bollinger Bands, green S = support, red R = resistance, dotted Fibonacci
              retracements, blue trend channel, and the suggested entry, stop and target.
            </Typography>
            <Box sx={{ mt: 2 }}>
              <IndicatorCharts chart={chart} />
            </Box>
          </>
        ) : (
          <Box sx={{ display: "flex", justifyContent: "center", py: 4 }}>
            <CircularProgress size={28} />
          </Box>
        )}
      </Section>

      <Box sx={{ display: "grid", gridTemplateColumns: { xs: "1fr", md: "1fr 1fr" }, gap: 2.5 }}>
        <Section title="Why this suggestion">
          <Box component="ul" sx={{ m: 0, pl: 2.5 }}>
            {signal.reasons.map((reason) => (
              <Typography component="li" key={reason} sx={{ mb: 0.5 }}>
                {reason}
              </Typography>
            ))}
          </Box>
          {patterns.length > 0 && (
            <>
              <Typography variant="subtitle2" sx={{ mt: 2, mb: 1 }}>
                Everything the scanner detected
              </Typography>
              <Stack direction="row" spacing={0.75} flexWrap="wrap" useFlexGap>
                {patterns.map((p) => (
                  <Chip
                    key={p.name}
                    size="small"
                    variant="outlined"
                    color={p.direction > 0 ? "success" : p.direction < 0 ? "error" : "default"}
                    label={p.name}
                  />
                ))}
              </Stack>
            </>
          )}
        </Section>

        <Section title="Technical indicators">
          <KeyValueTable rows={TECHNICAL_ROWS} values={signal.technicals} />
        </Section>
      </Box>

      {fundamentals && (
        <Box sx={{ display: "grid", gridTemplateColumns: { xs: "1fr", md: "1fr 1fr" }, gap: 2.5 }}>
          <Section title="Fundamentals">
            {instrument.asset_type === "commodity" ? (
              <Typography color="text.secondary">Commodities have no company financials; only news sentiment is used.</Typography>
            ) : (
              <KeyValueTable rows={FUNDAMENTAL_ROWS} values={fundamentals.metrics} />
            )}
            {(fundamentals.metrics?.events || []).length > 0 && (
              <>
                <Typography variant="subtitle2" sx={{ mt: 2 }}>
                  NSE filings in the last 7 days
                </Typography>
                {fundamentals.metrics.events.map((ev) => (
                  <Typography variant="body2" key={`${ev.title}${ev.published}`}>
                    {ev.kind === "results" ? "Results" : "Announcement"} · {formatDateTime(ev.published)} · {ev.summary || ev.title}
                  </Typography>
                ))}
              </>
            )}
            <Typography variant="caption" color="text.secondary" component="p" sx={{ mt: 1 }}>
              Updated {formatDateTime(fundamentals.updated_at)} · Sources: Yahoo Finance, NSE RSS
            </Typography>
          </Section>

          <Section title="Recent news">
            {fundamentals.news.length === 0 ? (
              <Typography color="text.secondary">No headlines in the last 7 days.</Typography>
            ) : (
              <Stack spacing={1.25}>
                {fundamentals.news.map((n) => {
                  const s = sentimentLabel(n.sentiment);
                  return (
                    <Box key={n.link || n.title}>
                      <Link href={n.link} target="_blank" rel="noopener noreferrer" underline="hover">
                        {n.title}
                      </Link>
                      <Typography variant="caption" color="text.secondary" component="div">
                        {formatDateTime(n.published)}
                        {s && (
                          <Chip size="small" variant="outlined" color={s.color} label={s.label.replace("News ", "")} sx={{ ml: 1, height: 18 }} />
                        )}
                      </Typography>
                    </Box>
                  );
                })}
              </Stack>
            )}
          </Section>
        </Box>
      )}

      <MarketDisclaimer />
    </Stack>
  );
}
