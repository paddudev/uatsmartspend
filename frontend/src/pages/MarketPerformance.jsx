import { useEffect, useState } from "react";
import { Link as RouterLink, useSearchParams } from "react-router-dom";
import {
  Alert,
  Box,
  Button,
  CircularProgress,
  Link,
  Paper,
  Stack,
  Tab,
  Table,
  TableBody,
  TableCell,
  TableContainer,
  TableHead,
  TableRow,
  Tabs,
  Typography,
  alpha,
  useTheme,
} from "@mui/material";
import ArrowBackIcon from "@mui/icons-material/ArrowBack";
import { Bar, BarChart, CartesianGrid, ResponsiveContainer, Tooltip, XAxis, YAxis } from "recharts";
import { getPerformance } from "../api/markets";
import { TIMEFRAMES, formatDateTime, formatPercent } from "../utils/marketFormat";

// Every number on this page comes from the walk-forward back-test: each test period is scored
// by a model trained only on earlier data (see markets/model.py).
const TOP_FEATURES = 15;
const HORIZON_UNIT = { hourly: "hours", daily: "trading days", weekly: "weeks" };

function errorText(err) {
  return err.response?.data?.detail || err.message;
}

function num(value, digits = 3) {
  return value == null ? "—" : value.toLocaleString("en-IN", { minimumFractionDigits: digits, maximumFractionDigits: digits });
}

function Section({ title, subtitle, children }) {
  return (
    <Paper sx={{ p: 2.5 }}>
      <Typography variant="h6" component="h2">
        {title}
      </Typography>
      {subtitle && (
        <Typography variant="body2" color="text.secondary" sx={{ mt: 0.5, mb: 2 }}>
          {subtitle}
        </Typography>
      )}
      {children}
    </Paper>
  );
}

function MetricTile({ label, value, hint }) {
  return (
    <Box sx={{ border: 1, borderColor: "shell.border", borderRadius: "10px", p: 1.75, minWidth: 0 }}>
      <Typography variant="body2" color="text.secondary">
        {label}
      </Typography>
      <Typography sx={{ fontSize: 22, fontWeight: 600, fontVariantNumeric: "tabular-nums", my: 0.25 }}>{value}</Typography>
      {hint && (
        <Typography variant="caption" color="text.secondary" sx={{ display: "block", lineHeight: 1.4 }}>
          {hint}
        </Typography>
      )}
    </Box>
  );
}

function TileGrid({ children }) {
  return (
    <Box sx={{ display: "grid", gap: 1.5, gridTemplateColumns: "repeat(auto-fill, minmax(190px, 1fr))" }}>{children}</Box>
  );
}

function ConfusionMatrix({ matrix }) {
  const theme = useTheme();
  const max = Math.max(1, ...matrix.counts.flat());
  const rowTotals = matrix.counts.map((row) => row.reduce((a, b) => a + b, 0));
  return (
    <TableContainer>
      <Table size="small" sx={{ width: "auto" }}>
        <TableHead>
          <TableRow>
            <TableCell>Actual ↓ / Predicted →</TableCell>
            {matrix.labels.map((label) => (
              <TableCell key={label} align="right">
                {label}
              </TableCell>
            ))}
            <TableCell align="right">Total</TableCell>
          </TableRow>
        </TableHead>
        <TableBody>
          {matrix.counts.map((row, i) => (
            <TableRow key={matrix.labels[i]}>
              <TableCell component="th" scope="row" sx={{ fontWeight: 600 }}>
                {matrix.labels[i]}
              </TableCell>
              {row.map((count, j) => (
                <TableCell
                  key={matrix.labels[j]}
                  align="right"
                  title={`${matrix.labels[i]} setups predicted ${matrix.labels[j]}: ${count.toLocaleString("en-IN")} (${formatPercent(count / rowTotals[i], { digits: 1 })} of actual ${matrix.labels[i]})`}
                  sx={{
                    fontVariantNumeric: "tabular-nums",
                    fontWeight: i === j ? 600 : 400,
                    bgcolor: alpha(theme.palette.primary.main, 0.06 + 0.5 * (count / max)),
                  }}
                >
                  {count.toLocaleString("en-IN")}
                  <Box component="span" sx={{ display: "block", fontSize: 11, color: "text.secondary" }}>
                    {formatPercent(count / rowTotals[i], { digits: 1 })}
                  </Box>
                </TableCell>
              ))}
              <TableCell align="right" sx={{ fontVariantNumeric: "tabular-nums" }}>
                {rowTotals[i].toLocaleString("en-IN")}
              </TableCell>
            </TableRow>
          ))}
        </TableBody>
      </Table>
    </TableContainer>
  );
}

function ImportanceChart({ title, rows, unit }) {
  const theme = useTheme();
  const [asTable, setAsTable] = useState(false);
  const top = rows.slice(0, TOP_FEATURES);
  return (
    <Box sx={{ minWidth: 0 }}>
      <Stack direction="row" justifyContent="space-between" alignItems="center" sx={{ mb: 1 }}>
        <Typography variant="subtitle1" sx={{ fontWeight: 600 }}>
          {title}
        </Typography>
        <Button size="small" onClick={() => setAsTable((v) => !v)}>
          {asTable ? "View as chart" : "View as table"}
        </Button>
      </Stack>
      {asTable ? (
        <Table size="small">
          <TableHead>
            <TableRow>
              <TableCell>Feature</TableCell>
              <TableCell align="right">Score drop ({unit})</TableCell>
              <TableCell align="right">± std</TableCell>
            </TableRow>
          </TableHead>
          <TableBody>
            {rows.map((r) => (
              <TableRow key={r.feature}>
                <TableCell>{r.feature}</TableCell>
                <TableCell align="right" sx={{ fontVariantNumeric: "tabular-nums" }}>
                  {num(r.mean, 4)}
                </TableCell>
                <TableCell align="right" sx={{ fontVariantNumeric: "tabular-nums" }}>
                  {num(r.std, 4)}
                </TableCell>
              </TableRow>
            ))}
          </TableBody>
        </Table>
      ) : (
        <ResponsiveContainer width="100%" height={top.length * 26 + 40}>
          <BarChart data={top} layout="vertical" margin={{ top: 4, right: 16, bottom: 4, left: 8 }}>
            <CartesianGrid horizontal={false} stroke={theme.palette.shell.border} />
            <XAxis type="number" tick={{ fontSize: 11, fill: theme.palette.text.secondary }} stroke={theme.palette.shell.border} />
            <YAxis
              type="category"
              dataKey="feature"
              width={150}
              interval={0}
              tick={{ fontSize: 11, fill: theme.palette.text.secondary }}
              stroke={theme.palette.shell.border}
            />
            <Tooltip
              cursor={{ fill: alpha(theme.palette.primary.main, 0.08) }}
              formatter={(value, _name, item) => [`${num(value, 4)} ± ${num(item.payload.std, 4)}`, `Score drop (${unit})`]}
              contentStyle={{
                backgroundColor: theme.palette.background.paper,
                border: `1px solid ${theme.palette.shell.border}`,
                borderRadius: 8,
                fontSize: 12,
              }}
            />
            <Bar dataKey="mean" fill={theme.palette.primary.main} barSize={12} radius={[0, 4, 4, 0]} />
          </BarChart>
        </ResponsiveContainer>
      )}
    </Box>
  );
}

const SIDES = [
  ["buy", "BUY"],
  ["short", "SHORT"],
];

function signedR(value) {
  return value == null ? "—" : `${value >= 0 ? "+" : ""}${num(value, 2)} R`;
}

function ruleText(side) {
  if (side.threshold == null) return "No cut-off passed the back-test, so this side shows no strong cards.";
  const cond =
    side.rule === "combined" && side.min_r != null
      ? `win probability ≥ ${side.threshold} and expected profit > ${num(side.min_r, 2)} R`
      : `win probability ≥ ${side.threshold}`;
  return `Strong when ${cond}.`;
}

function StrongSide({ side, label, bar }) {
  const has = side.threshold != null;
  const best = has ? null : [...(side.table || [])].filter((r) => r.signals >= 30).sort((a, b) => b.win_rate - a.win_rate)[0];
  return (
    <Box sx={{ minWidth: 0 }}>
      <Typography variant="subtitle1" sx={{ fontWeight: 600, mb: 1 }}>
        {label}
      </Typography>
      <TileGrid>
        <MetricTile
          label="Strong-call win rate"
          value={has ? formatPercent(side.win_rate, { digits: 1 }) : "—"}
          hint={`Break-even ${formatPercent(side.break_even_win_rate, { digits: 1 })} at the average ${num(side.avg_rr, 2)} R:R · bar ${formatPercent(bar, { digits: 0 })}`}
        />
        <MetricTile label="Average profit per trade" value={has ? signedR(side.avg_r) : "—"} hint="In R: 1 R = the distance from entry to stop" />
        <MetricTile
          label="Test calls"
          value={has ? side.signals.toLocaleString("en-IN") : "0"}
          hint={has ? `About ${num(side.calls_per_month, 1)} a month` : "Fewer than 30 calls met the bar"}
        />
        <MetricTile
          label="Every setup"
          value={formatPercent(side.base_win_rate, { digits: 1 })}
          hint={`Win rate of all ${(side.setups || 0).toLocaleString("en-IN")} test setups, avg ${signedR(side.base_avg_r)}`}
        />
      </TileGrid>
      <Typography variant="body2" sx={{ mt: 1.5 }}>
        {ruleText(side)}
      </Typography>
      {best && (
        <Typography variant="body2" color="text.secondary">
          Best cut-off with 30+ calls: p ≥ {best.threshold}, {best.signals.toLocaleString("en-IN")} calls, won{" "}
          {formatPercent(best.win_rate, { digits: 1 })}, {signedR(best.avg_r)}.
        </Typography>
      )}
    </Box>
  );
}

function CutoffTable({ side, label }) {
  const chosen = side.rule === "classifier" ? side.threshold : null;
  return (
    <Box sx={{ minWidth: 0 }}>
      <Typography variant="subtitle1" sx={{ fontWeight: 600, mb: 1 }}>
        {label} · every setup wins {formatPercent(side.base_win_rate, { digits: 1 })}
      </Typography>
      <TableContainer>
        <Table size="small">
          <TableHead>
            <TableRow>
              <TableCell>Win prob. ≥</TableCell>
              <TableCell align="right">Calls</TableCell>
              <TableCell align="right">Won</TableCell>
              <TableCell align="right">Stopped</TableCell>
              <TableCell align="right">Timed out</TableCell>
              <TableCell align="right">Avg profit</TableCell>
              <TableCell align="right">Per month</TableCell>
            </TableRow>
          </TableHead>
          <TableBody>
            {(side.table || [])
              .filter((r) => r.signals > 0)
              .map((r) => (
                <TableRow key={r.threshold} selected={r.threshold === chosen}>
                  <TableCell>
                    {r.threshold.toFixed(2)}
                    {r.threshold === chosen ? " · strong" : ""}
                  </TableCell>
                  <TableCell align="right">{r.signals.toLocaleString("en-IN")}</TableCell>
                  <TableCell align="right">{formatPercent(r.win_rate, { digits: 1 })}</TableCell>
                  <TableCell align="right">{formatPercent(r.loss_rate, { digits: 1 })}</TableCell>
                  <TableCell align="right">{formatPercent(r.timeout_rate, { digits: 1 })}</TableCell>
                  <TableCell align="right">{signedR(r.avg_r)}</TableCell>
                  <TableCell align="right">{num(r.calls_per_month, 1)}</TableCell>
                </TableRow>
              ))}
          </TableBody>
        </Table>
      </TableContainer>
    </Box>
  );
}

function AblationTable({ rows }) {
  return (
    <TableContainer>
      <Table size="small">
        <TableHead>
          <TableRow>
            <TableCell>Features</TableCell>
            <TableCell align="right">BUY strong calls</TableCell>
            <TableCell align="right">BUY win</TableCell>
            <TableCell align="right">BUY best 100+ calls</TableCell>
            <TableCell align="right">SHORT best 100+ calls</TableCell>
            <TableCell>Kept</TableCell>
          </TableRow>
        </TableHead>
        <TableBody>
          {rows.map((r) => (
            <TableRow key={r.group} selected={r.kept}>
              <TableCell>{r.group}</TableCell>
              <TableCell align="right">{r.buy_calls ?? "—"}</TableCell>
              <TableCell align="right">{formatPercent(r.buy_win, { digits: 1 })}</TableCell>
              <TableCell align="right">{formatPercent(r.buy_best, { digits: 1 })}</TableCell>
              <TableCell align="right">{formatPercent(r.short_best, { digits: 1 })}</TableCell>
              <TableCell>{r.kept ? "Yes" : "No"}</TableCell>
            </TableRow>
          ))}
        </TableBody>
      </Table>
    </TableContainer>
  );
}

function ModelMetrics({ side, horizon }) {
  const ev = side.evaluation;
  if (!ev) return <Typography variant="body2">No evaluation recorded for this side.</Typography>;
  const c = ev.classification;
  const r = ev.regression;
  return (
    <Stack spacing={3}>
      <Box>
        <Typography variant="subtitle1" sx={{ fontWeight: 600, mb: 1 }}>
          Classification · win vs not, on every test setup (predicted win = probability ≥ 0.5)
        </Typography>
        <TileGrid>
          <MetricTile label="Accuracy" value={formatPercent(c.accuracy, { digits: 1 })} hint={`Always guessing "not win": ${formatPercent(c.majority_class_accuracy, { digits: 1 })}`} />
          <MetricTile label="Balanced accuracy" value={formatPercent(c.balanced_accuracy, { digits: 1 })} hint="Average of the two recalls. Chance: 50%" />
          <MetricTile label="Precision" value={formatPercent(c.precision, { digits: 1 })} hint="Of setups predicted to win, share that won" />
          <MetricTile label="Recall" value={formatPercent(c.recall, { digits: 1 })} hint="Of the winners, share predicted" />
          <MetricTile label="F1" value={num(c.f1)} hint="Balance of precision and recall" />
          <MetricTile label="ROC-AUC" value={num(c.roc_auc)} hint="How well probabilities rank winners above losers. Chance: 0.5" />
          <MetricTile label="Log loss" value={num(c.log_loss)} hint="Penalty for confident wrong probabilities. Lower is better" />
          <MetricTile label="Brier score" value={num(c.brier)} hint="Squared error of the probabilities. Lower is better" />
        </TileGrid>
        <Typography variant="subtitle1" sx={{ fontWeight: 600, mt: 3, mb: 1 }}>
          Confusion matrix
        </Typography>
        <ConfusionMatrix matrix={c.confusion_matrix} />
      </Box>
      <Box>
        <Typography variant="subtitle1" sx={{ fontWeight: 600, mb: 1 }}>
          Regression · profit per trade in R over up to {horizon} (capped at {r.clip[0]} to +{r.clip[1]} R)
        </Typography>
        <TileGrid>
          <MetricTile label="MAE" value={`${num(r.mae)} R`} hint={`Predicting the average: ${num(r.baseline_mae)} R`} />
          <MetricTile label="MSE" value={num(r.mse)} hint="Mean squared error, R²" />
          <MetricTile label="RMSE" value={`${num(r.rmse)} R`} hint={`Predicting the average: ${num(r.baseline_rmse)} R`} />
          <MetricTile label="R²" value={num(r.r2)} hint="0 = no better than predicting the average; below 0 = worse" />
        </TileGrid>
        <Typography variant="body2" color="text.secondary" sx={{ mt: 1 }}>
          Expected-profit model {side.regressor_enabled ? "in use for strong cards" : "not used: it added no strong calls in the back-test"}.
        </Typography>
      </Box>
      {ev.feature_importance && (
        <Box>
          <Typography variant="body2" color="text.secondary" sx={{ mb: 1 }}>
            Feature importance (tree-based models): permutation importance on {ev.feature_importance.rows.toLocaleString("en-IN")} setups
            of the last test period, how much the score drops when one feature is shuffled. Top {TOP_FEATURES} shown.
          </Typography>
          <Box sx={{ display: "grid", gap: 3, gridTemplateColumns: { xs: "1fr", lg: "1fr 1fr" } }}>
            <ImportanceChart title="Win classifier" rows={ev.feature_importance.classifier} unit="log loss" />
            <ImportanceChart title="Profit regressor" rows={ev.feature_importance.regressor} unit="R²" />
          </Box>
        </Box>
      )}
    </Stack>
  );
}

function PerformanceBody({ perf }) {
  const { metrics, timeframe, label } = perf;
  const [detail, setDetail] = useState("buy");
  if (!metrics.buy?.table) {
    return (
      <Alert severity="warning">
        This model was trained before win-rate metrics were recorded. They appear after the next retrain (every Sunday, or
        run <code>python -m markets.worker --job train_{timeframe}</code>).
      </Alert>
    );
  }
  const horizon = `${label.hold_bars} ${HORIZON_UNIT[timeframe]}`;
  const period = metrics.buy.test_period;

  return (
    <Stack spacing={2.5}>
      {perf.skipped_retrains?.length > 0 && (
        <Alert severity="warning">
          {perf.skipped_retrains.map((s) => (
            <Typography key={s.trained_at} variant="body2">
              Retrain on {formatDateTime(s.trained_at)} not used: {s.reason}.
            </Typography>
          ))}
          <Typography variant="body2">
            The figures below are for the model in use. To use a newer model anyway, run{" "}
            <code>python -m markets.worker --job train_{timeframe} --force</code>.
          </Typography>
        </Alert>
      )}
      <Alert severity="info">
        <Typography variant="body2">
          <strong>Trained {formatDateTime(perf.trained_at)}</strong>
          {period && (
            <>
              {" "}
              · Tested on {formatDateTime(period.from)} – {formatDateTime(period.to)}
            </>
          )}
          {metrics.features ? ` · features: ${metrics.features}` : ""}
        </Typography>
        <Typography variant="body2">
          Every bar with a trade setup (reward at least {label.min_risk_reward}× the risk) is played forward: it{" "}
          <strong>wins</strong> if the target is hit before the stop within {horizon}, <strong>loses</strong> if the stop is hit
          first (a bar touching both counts as a loss), otherwise it <strong>times out</strong> at the last close. All figures
          are out of sample: each test period was scored by a model trained only on earlier data.
        </Typography>
      </Alert>

      <Section
        title="Strong-call win rate"
        subtitle={`A cut-off becomes the strong rule only if its back-tested calls win at least ${formatPercent(label.min_win_rate, { digits: 0 })} of the time, make money on average and number 30 or more.`}
      >
        <Box sx={{ display: "grid", gap: 3, gridTemplateColumns: { xs: "1fr", lg: "1fr 1fr" } }}>
          {SIDES.map(([name, text]) => (
            <StrongSide key={name} side={metrics[name]} label={text} bar={label.min_win_rate} />
          ))}
        </Box>
      </Section>

      <Section title="Win rate by probability cut-off" subtitle="Win classifier alone. The highlighted row is the strong rule when it uses the classifier alone.">
        <Box sx={{ display: "grid", gap: 3, gridTemplateColumns: { xs: "1fr", xl: "1fr 1fr" } }}>
          {SIDES.map(([name, text]) => (
            <CutoffTable key={name} side={metrics[name]} label={text} />
          ))}
        </Box>
      </Section>

      {metrics.ablation?.length > 0 && (
        <Section
          title="Feature groups tested"
          subtitle="Each group was added to the base features on its own and back-tested; a group is kept only if it raised the win rate or the number of calls at the bar."
        >
          <AblationTable rows={metrics.ablation} />
        </Section>
      )}

      <Section title="Model metrics" subtitle="Standard classification, regression and tree-based metrics on every test setup, not just the strong calls.">
        <Tabs value={detail} onChange={(_, v) => setDetail(v)} sx={{ mb: 2, borderBottom: 1, borderColor: "shell.border" }}>
          {SIDES.map(([name, text]) => (
            <Tab key={name} value={name} label={`${text} model`} />
          ))}
        </Tabs>
        <ModelMetrics side={metrics[detail]} horizon={horizon} />
      </Section>

      <Section title="Not applicable">
        <Stack spacing={1}>
          <Typography variant="body2">
            <strong>Clustering (Silhouette score, Davies-Bouldin index):</strong> the module has no clustering model, so
            there is nothing to score.
          </Typography>
          <Typography variant="body2">
            <strong>Gini and entropy:</strong> split criteria of single decision trees and random forests. These models are
            gradient-boosted trees, which split on the loss gradient instead, so the comparable view is the feature
            importance above.
          </Typography>
        </Stack>
      </Section>
    </Stack>
  );
}

export default function MarketPerformance() {
  const [params, setParams] = useSearchParams();
  const requested = params.get("timeframe");
  const timeframe = TIMEFRAMES.some((tf) => tf.value === requested) ? requested : "daily";
  const [result, setResult] = useState({ timeframe: null, perf: null, error: "" });

  useEffect(() => {
    let cancelled = false;
    getPerformance(timeframe)
      .then((perf) => !cancelled && setResult({ timeframe, perf, error: "" }))
      .catch((err) => !cancelled && setResult({ timeframe, perf: null, error: errorText(err) }));
    return () => {
      cancelled = true;
    };
  }, [timeframe]);

  const loading = result.timeframe !== timeframe;

  return (
    <Stack spacing={2.5}>
      <Stack direction="row" alignItems="center" justifyContent="space-between" flexWrap="wrap" useFlexGap spacing={2} sx={{ width: "100%" }}>
        <Typography variant="h4" component="h1">
          Model performance
        </Typography>
        <Link component={RouterLink} to="/app/markets/signals" underline="hover" sx={{ display: "inline-flex", alignItems: "center", gap: 0.5 }}>
          <ArrowBackIcon fontSize="small" /> Market Signal
        </Link>
      </Stack>

      <Tabs value={timeframe} onChange={(_, v) => setParams({ timeframe: v })} sx={{ borderBottom: 1, borderColor: "shell.border" }}>
        {TIMEFRAMES.map((tf) => (
          <Tab key={tf.value} value={tf.value} label={tf.label} />
        ))}
      </Tabs>

      {loading ? (
        <Box sx={{ display: "flex", justifyContent: "center", py: 6 }}>
          <CircularProgress />
        </Box>
      ) : result.error ? (
        <Alert severity="error">{result.error}</Alert>
      ) : (
        <PerformanceBody perf={result.perf} />
      )}
    </Stack>
  );
}
