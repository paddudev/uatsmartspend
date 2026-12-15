import { useCallback, useEffect, useState } from "react";
import {
  Alert,
  Box,
  Button,
  Chip,
  CircularProgress,
  MenuItem,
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
  TextField,
  Tooltip,
  Typography,
} from "@mui/material";
import ModelTrainingIcon from "@mui/icons-material/ModelTraining";
import ThumbDownIcon from "@mui/icons-material/ThumbDown";
import ThumbUpIcon from "@mui/icons-material/ThumbUp";
import { getCodyOverview, getCodyQueue, retrainCody, reviewCodyQuestion } from "../api/cody";

const STATUS_LABELS = { labelled: "Labelled", unsupported: "Can't answer yet", ignored: "Ignored" };

function when(value) {
  return value ? new Date(value).toLocaleString(undefined, { dateStyle: "medium", timeStyle: "short" }) : "–";
}

function percent(value) {
  return value === null || value === undefined ? "–" : `${(value * 100).toFixed(1)}%`;
}

function errorText(err) {
  return err?.response?.data?.detail || "Something went wrong. Try again.";
}

function StatTile({ label, value, hint }) {
  return (
    <Paper elevation={1} sx={{ p: 2, flex: "1 1 150px", minWidth: 150 }}>
      <Typography variant="body2" color="text.secondary">{label}</Typography>
      <Typography variant="h5" sx={{ fontWeight: 600, mt: 0.5 }}>{value}</Typography>
      {hint && <Typography variant="caption" color="text.secondary">{hint}</Typography>}
    </Paper>
  );
}

function IntentChip({ intent, confidence, intents }) {
  if (intent === "fallback") return <Chip size="small" color="warning" label="Not sure" />;
  const label = intents.find((i) => i.name === intent)?.label || intent;
  return (
    <Stack direction="row" spacing={0.75} sx={{ alignItems: "center" }}>
      <span>{label}</span>
      {confidence !== null && confidence !== undefined && (
        <Chip size="small" variant="outlined" label={`${Math.round(confidence * 100)}%`} />
      )}
    </Stack>
  );
}

function ReviewRow({ item, intents, onReviewed, onError }) {
  const guess = intents.some((i) => i.name === item.intent) ? item.intent : "";
  const [intent, setIntent] = useState(guess);
  const [busy, setBusy] = useState(false);

  async function act(action) {
    setBusy(true);
    try {
      await reviewCodyQuestion(item.id, action, action === "label" ? intent : undefined);
      onReviewed(item.id);
    } catch (err) {
      onError(errorText(err));
    } finally {
      setBusy(false);
    }
  }

  return (
    <TableRow>
      <TableCell sx={{ maxWidth: 320 }}>
        <Typography variant="body2" sx={{ fontWeight: 500 }}>{item.text}</Typography>
        <Tooltip title={item.answer_text}>
          <Typography variant="caption" color="text.secondary" noWrap component="div" sx={{ maxWidth: 320 }}>
            Cody: {item.answer_text}
          </Typography>
        </Tooltip>
      </TableCell>
      <TableCell>
        <IntentChip intent={item.intent} confidence={item.confidence} intents={intents} />
      </TableCell>
      <TableCell>
        {item.feedback === -1 && <ThumbDownIcon fontSize="small" color="error" aria-label="Not helpful" />}
        {item.feedback === 1 && <ThumbUpIcon fontSize="small" color="success" aria-label="Helpful" />}
      </TableCell>
      <TableCell>
        <Typography variant="body2">{item.username || "–"}</Typography>
        <Typography variant="caption" color="text.secondary">{when(item.created_at)}</Typography>
      </TableCell>
      <TableCell sx={{ minWidth: 380 }}>
        <Stack direction="row" spacing={1} sx={{ alignItems: "center", flexWrap: "wrap", rowGap: 1 }}>
          <TextField
            select
            size="small"
            label="Should have been"
            value={intent}
            onChange={(e) => setIntent(e.target.value)}
            sx={{ minWidth: 190 }}
          >
            {intents.map((i) => (
              <MenuItem key={i.name} value={i.name}>{i.label}</MenuItem>
            ))}
          </TextField>
          <Button size="small" variant="contained" disabled={!intent || busy} onClick={() => act("label")}>
            Save
          </Button>
          <Tooltip title="Cody should say it can't answer this yet. Added to the wishlist.">
            <span>
              <Button size="small" disabled={busy} onClick={() => act("unsupported")}>Can't answer yet</Button>
            </span>
          </Tooltip>
          <Tooltip title="Junk or test: don't learn from it.">
            <span>
              <Button size="small" color="inherit" disabled={busy} onClick={() => act("ignore")}>Ignore</Button>
            </span>
          </Tooltip>
        </Stack>
      </TableCell>
    </TableRow>
  );
}

function SimpleTable({ columns, rows, empty }) {
  if (!rows.length) {
    return <Typography color="text.secondary" sx={{ p: 2 }}>{empty}</Typography>;
  }
  return (
    <TableContainer>
      <Table size="small">
        <TableHead>
          <TableRow>
            {columns.map((c) => <TableCell key={c}>{c}</TableCell>)}
          </TableRow>
        </TableHead>
        <TableBody>
          {rows.map((row, i) => (
            <TableRow key={i}>
              {row.map((cell, j) => <TableCell key={j}>{cell}</TableCell>)}
            </TableRow>
          ))}
        </TableBody>
      </Table>
    </TableContainer>
  );
}

export default function CodyTraining() {
  const [overview, setOverview] = useState(null);
  const [tab, setTab] = useState("todo");
  const [queue, setQueue] = useState([]);
  const [loadingQueue, setLoadingQueue] = useState(true);
  const [error, setError] = useState("");
  const [training, setTraining] = useState(false);
  const [lastRun, setLastRun] = useState(null);

  const loadOverview = useCallback(() => {
    getCodyOverview().then(setOverview).catch((err) => setError(errorText(err)));
  }, []);

  const fetchQueue = useCallback((status) => {
    getCodyQueue(status)
      .then(setQueue)
      .catch((err) => setError(errorText(err)))
      .finally(() => setLoadingQueue(false));
  }, []);

  useEffect(() => {
    loadOverview();
    fetchQueue("todo");
  }, [loadOverview, fetchQueue]);

  function changeTab(status) {
    setTab(status);
    if (status === "todo" || status === "done") {
      setQueue([]);
      setLoadingQueue(true);
      fetchQueue(status);
    }
  }

  function handleReviewed(id) {
    setQueue((prev) => prev.filter((q) => q.id !== id));
    loadOverview();
  }

  async function undo(id) {
    try {
      await reviewCodyQuestion(id, "reset");
      handleReviewed(id);
    } catch (err) {
      setError(errorText(err));
    }
  }

  async function handleRetrain() {
    setTraining(true);
    setError("");
    try {
      setLastRun(await retrainCody());
      loadOverview();
    } catch (err) {
      setError(errorText(err));
    } finally {
      setTraining(false);
    }
  }

  if (!overview) {
    return error ? <Alert severity="error">{error}</Alert> : <CircularProgress />;
  }

  const stats = overview.last_30_days;
  const intents = overview.intents;
  const answeredShare = stats.questions ? `${Math.round((stats.answered / stats.questions) * 100)}%` : "–";
  const latestRun = overview.runs[0];

  return (
    <>
      <Stack direction="row" sx={{ alignItems: "center", justifyContent: "space-between", mb: 1, flexWrap: "wrap", gap: 1 }}>
        <Typography variant="h4">Cody Training</Typography>
        <Button
          variant="contained"
          startIcon={training ? <CircularProgress size={18} color="inherit" /> : <ModelTrainingIcon />}
          disabled={training}
          onClick={handleRetrain}
        >
          {training ? "Training…" : "Retrain Cody"}
        </Button>
      </Stack>
      <Typography variant="body2" color="text.secondary" sx={{ mb: 2, maxWidth: 820 }}>
        Questions Cody wasn't sure about, couldn't answer, or got a thumbs down for land here. Tell Cody what each one
        should have been, then retrain. The new model goes live only if it scores at least as well as the current one
        on the same questions.
      </Typography>

      {error && <Alert severity="error" onClose={() => setError("")} sx={{ mb: 2 }}>{error}</Alert>}
      {lastRun && (
        <Alert severity={lastRun.saved ? "success" : "info"} onClose={() => setLastRun(null)} sx={{ mb: 2 }}>
          {lastRun.reason}
        </Alert>
      )}

      <Stack direction="row" sx={{ flexWrap: "wrap", gap: 2, mb: 3 }}>
        <StatTile label="Questions (30 days)" value={stats.questions} />
        <StatTile label="Answered" value={answeredShare} hint={`${stats.unsure} unsure · ${stats.unsupported} can't answer`} />
        <StatTile label="Feedback" value={`${stats.thumbs_up} 👍 · ${stats.thumbs_down} 👎`} />
        <StatTile label="To review" value={overview.to_review} />
        <StatTile label="Waiting for training" value={overview.waiting_for_training} hint="reviews not yet in the model" />
        <StatTile
          label="Model accuracy"
          value={percent(latestRun?.accuracy)}
          hint={latestRun ? `last trained ${when(latestRun.trained_at)}` : "not retrained yet"}
        />
      </Stack>

      <Paper elevation={1}>
        <Tabs value={tab} onChange={(_, v) => changeTab(v)} sx={{ borderBottom: 1, borderColor: "divider", px: 1 }} variant="scrollable">
          <Tab value="todo" label={`To review (${overview.to_review})`} />
          <Tab value="done" label="Reviewed" />
          <Tab value="wishlist" label={`Wishlist (${overview.wishlist.length})`} />
          <Tab value="runs" label="Training runs" />
          <Tab value="weekly" label="Weekly" />
        </Tabs>

        <Box sx={{ p: tab === "todo" || tab === "done" ? 0 : 1 }}>
          {(tab === "todo" || tab === "done") && loadingQueue && <CircularProgress size={24} sx={{ m: 2 }} />}

          {tab === "todo" && !loadingQueue && (
            queue.length ? (
              <TableContainer>
                <Table size="small">
                  <TableHead>
                    <TableRow>
                      <TableCell>Question</TableCell>
                      <TableCell>Cody understood</TableCell>
                      <TableCell>Feedback</TableCell>
                      <TableCell>Asked by</TableCell>
                      <TableCell>Your decision</TableCell>
                    </TableRow>
                  </TableHead>
                  <TableBody>
                    {queue.map((item) => (
                      <ReviewRow key={item.id} item={item} intents={intents} onReviewed={handleReviewed} onError={setError} />
                    ))}
                  </TableBody>
                </Table>
              </TableContainer>
            ) : (
              <Typography color="text.secondary" sx={{ p: 2 }}>Nothing to review. Cody is handling everything it's been asked.</Typography>
            )
          )}

          {tab === "done" && !loadingQueue && (
            <SimpleTable
              columns={["Question", "Cody understood", "Decision", "Reviewed", ""]}
              empty="No reviewed questions yet."
              rows={queue.map((item) => [
                item.text,
                <IntentChip key="i" intent={item.intent} confidence={item.confidence} intents={intents} />,
                item.review_status === "labelled"
                  ? intents.find((i) => i.name === item.reviewed_intent)?.label || item.reviewed_intent
                  : STATUS_LABELS[item.review_status],
                when(item.reviewed_at),
                <Button key="u" size="small" onClick={() => undo(item.id)}>Undo</Button>,
              ])}
            />
          )}

          {tab === "wishlist" && (
            <>
              <Typography variant="body2" color="text.secondary" sx={{ p: 1 }}>
                Questions marked “Can't answer yet”: a list of what users want Cody to learn next.
              </Typography>
              <SimpleTable
                columns={["Question", "Times asked", "Last asked"]}
                empty="Nothing on the wishlist yet."
                rows={overview.wishlist.map((w) => [w.text, w.times, when(w.last_asked)])}
              />
            </>
          )}

          {tab === "runs" && (
            <>
              <SimpleTable
                columns={["When", "Trigger", "Result", "Accuracy", "Reviewed questions", "Details"]}
                empty="Cody hasn't been retrained from reviews yet."
                rows={overview.runs.map((r) => [
                  when(r.trained_at),
                  r.trigger,
                  <Chip key="s" size="small" color={r.saved ? "success" : "default"} label={r.saved ? "Kept" : "Not kept"} />,
                  `${percent(r.metrics?.live_accuracy)} → ${percent(r.accuracy)}`,
                  r.reviewed_examples,
                  r.reason,
                ])}
              />
              {latestRun?.metrics?.per_intent_f1 && (
                <Box sx={{ mt: 2 }}>
                  <Typography variant="subtitle2" sx={{ px: 1 }}>How well Cody recognises each kind of question (latest run, F1)</Typography>
                  <SimpleTable
                    columns={["Kind of question", "F1", "Examples"]}
                    empty=""
                    rows={Object.entries(latestRun.metrics.per_intent_f1)
                      .sort((a, b) => a[1] - b[1])
                      .map(([name, f1]) => [
                        intents.find((i) => i.name === name)?.label || name,
                        percent(f1),
                        latestRun.metrics.examples_per_intent?.[name] ?? "–",
                      ])}
                  />
                </Box>
              )}
            </>
          )}

          {tab === "weekly" && (
            <SimpleTable
              columns={["Week of", "Questions", "Answered", "Answered %"]}
              empty="No questions yet."
              rows={overview.weekly.map((w) => [
                new Date(w.week).toLocaleDateString(undefined, { dateStyle: "medium" }),
                w.questions,
                w.answered,
                w.questions ? `${Math.round((w.answered / w.questions) * 100)}%` : "–",
              ])}
            />
          )}
        </Box>
      </Paper>
    </>
  );
}
