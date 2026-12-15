import { useEffect, useRef, useState } from "react";
import { Link as RouterLink } from "react-router-dom";
import Markdown from "react-markdown";
import {
  Alert,
  Avatar,
  Box,
  Button,
  Chip,
  CircularProgress,
  IconButton,
  Paper,
  Stack,
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableRow,
  TextField,
  Tooltip,
  Typography,
} from "@mui/material";
import CloseIcon from "@mui/icons-material/Close";
import AddCommentOutlinedIcon from "@mui/icons-material/AddCommentOutlined";
import SendIcon from "@mui/icons-material/Send";
import SmartToyOutlinedIcon from "@mui/icons-material/SmartToyOutlined";
import ThumbUpOutlinedIcon from "@mui/icons-material/ThumbUpOutlined";
import ThumbUpIcon from "@mui/icons-material/ThumbUp";
import ThumbDownOutlinedIcon from "@mui/icons-material/ThumbDownOutlined";
import ThumbDownIcon from "@mui/icons-material/ThumbDown";
import { askCody, getCodyHistory, newCodyChat, sendCodyFeedback } from "../../api/cody";
import { SHORTCUT_LABEL } from "./shortcut";

const STARTERS = [
  "Which category was highest this year?",
  "How much did I spend last month?",
  "How do I reset my profile?",
  "What can you do?",
];

function errorText(err) {
  if (err?.response?.status === 401) return "Your session has expired. Sign out and sign in again to use Cody.";
  if (err?.response?.status === 403) return "Your user group doesn't have access to Cody.";
  if (err?.response?.status === 429) return err.response.data?.detail || "You're asking very fast. Wait a moment and try again.";
  return err?.response?.data?.detail || "Cody couldn't reach SmartSpend. Try again in a moment.";
}

function AnswerTable({ table }) {
  if (!table?.columns?.length) return null;
  return (
    <Box sx={{ overflowX: "auto", mt: 1 }}>
      <Table size="small">
        <TableHead>
          <TableRow>
            {table.columns.map((c) => (
              <TableCell key={c} sx={{ fontWeight: 600, px: 1 }}>{c}</TableCell>
            ))}
          </TableRow>
        </TableHead>
        <TableBody>
          {table.rows.map((row, i) => (
            <TableRow key={i}>
              {row.map((cell, j) => (
                <TableCell key={j} sx={{ px: 1 }}>{cell}</TableCell>
              ))}
            </TableRow>
          ))}
        </TableBody>
      </Table>
    </Box>
  );
}

function CodyReply({ message, onAsk, onFeedback }) {
  const { answer } = message;
  return (
    <Stack direction="row" spacing={1} sx={{ alignItems: "flex-start" }}>
      <Avatar sx={{ width: 28, height: 28, bgcolor: "primary.main" }}>
        <SmartToyOutlinedIcon sx={{ fontSize: 18 }} />
      </Avatar>
      <Box sx={{ minWidth: 0, flex: 1 }}>
        <Box
          sx={{
            bgcolor: "action.hover",
            borderRadius: 2,
            px: 1.5,
            py: 1,
            fontSize: 14,
            "& p": { my: 0.5 },
            "& ol, & ul": { my: 0.5, pl: 2.5 },
            "& li": { mb: 0.25 },
          }}
        >
          <Markdown>{answer.text}</Markdown>
          <AnswerTable table={answer.table} />
          {answer.link && (
            <Button
              component={RouterLink}
              to={answer.link.to}
              size="small"
              variant="outlined"
              sx={{ mt: 1 }}
            >
              Open {answer.link.label}
            </Button>
          )}
        </Box>
        {answer.suggestions?.length > 0 && (
          <Stack direction="row" sx={{ flexWrap: "wrap", gap: 0.75, mt: 1 }}>
            {answer.suggestions.map((s) => (
              <Chip key={s.text} label={s.label} size="small" variant="outlined" onClick={() => onAsk(s.text)} />
            ))}
          </Stack>
        )}
        {message.id && (
          <Stack direction="row" spacing={0.25} sx={{ mt: 0.25 }}>
            <Tooltip title="Helpful">
              <IconButton size="small" aria-label="Helpful" onClick={() => onFeedback(message, message.feedback === 1 ? 0 : 1)}>
                {message.feedback === 1 ? <ThumbUpIcon sx={{ fontSize: 16 }} /> : <ThumbUpOutlinedIcon sx={{ fontSize: 16 }} />}
              </IconButton>
            </Tooltip>
            <Tooltip title="Not helpful">
              <IconButton size="small" aria-label="Not helpful" onClick={() => onFeedback(message, message.feedback === -1 ? 0 : -1)}>
                {message.feedback === -1 ? <ThumbDownIcon sx={{ fontSize: 16 }} /> : <ThumbDownOutlinedIcon sx={{ fontSize: 16 }} />}
              </IconButton>
            </Tooltip>
          </Stack>
        )}
      </Box>
    </Stack>
  );
}

function UserBubble({ text }) {
  return (
    <Box sx={{ alignSelf: "flex-end", maxWidth: "85%" }}>
      <Box sx={{ bgcolor: "primary.main", color: "primary.contrastText", borderRadius: 2, px: 1.5, py: 1, fontSize: 14 }}>
        {text}
      </Box>
    </Box>
  );
}

export default function CodyPanel({ top, onClose }) {
  const [messages, setMessages] = useState([]);
  const [loading, setLoading] = useState(true);
  const [sending, setSending] = useState(false);
  const [error, setError] = useState("");
  const [input, setInput] = useState("");
  const listRef = useRef(null);
  const inputRef = useRef(null);

  useEffect(() => {
    getCodyHistory()
      .then((data) => setMessages(data.messages))
      .catch((err) => setError(errorText(err)))
      .finally(() => setLoading(false));
    inputRef.current?.focus();
  }, []);

  useEffect(() => {
    listRef.current?.scrollTo({ top: listRef.current.scrollHeight, behavior: "smooth" });
  }, [messages, sending]);

  async function ask(text) {
    const question = text.trim();
    if (!question || sending) return;
    setInput("");
    setError("");
    setSending(true);
    setMessages((prev) => [...prev, { pending: true, text: question }]);
    try {
      const reply = await askCody(question);
      setMessages((prev) => [...prev.filter((m) => !m.pending), reply]);
    } catch (err) {
      setMessages((prev) => prev.filter((m) => !m.pending));
      setInput(question);
      setError(errorText(err));
    } finally {
      setSending(false);
      inputRef.current?.focus();
    }
  }

  async function startNewChat() {
    setError("");
    try {
      await newCodyChat();
      setMessages([]);
    } catch (err) {
      setError(errorText(err));
    }
  }

  async function feedback(message, value) {
    setMessages((prev) => prev.map((m) => (m.id === message.id ? { ...m, feedback: value || null } : m)));
    try {
      await sendCodyFeedback(message.id, value);
    } catch (err) {
      setError(errorText(err));
    }
  }

  return (
    <Paper
      elevation={1}
      role="complementary"
      aria-label="Cody assistant"
      onKeyDown={(e) => {
        if (e.key === "Escape") onClose();
      }}
      sx={{
        position: "fixed",
        top,
        right: 16,
        bottom: 16,
        width: { xs: "calc(100vw - 32px)", sm: 380 },
        zIndex: (theme) => theme.zIndex.drawer + 2,
        display: "flex",
        flexDirection: "column",
        overflow: "hidden",
        borderRadius: 2,
        boxShadow: "0 8px 24px rgba(25, 32, 41, 0.16)",
      }}
    >
      <Stack
        direction="row"
        sx={{ alignItems: "center", px: 2, py: 1.25, borderBottom: 1, borderColor: "divider" }}
      >
        <Avatar sx={{ width: 32, height: 32, bgcolor: "primary.main", mr: 1.25 }}>
          <SmartToyOutlinedIcon sx={{ fontSize: 20 }} />
        </Avatar>
        <Box sx={{ flex: 1 }}>
          <Typography variant="subtitle1" sx={{ fontWeight: 600, lineHeight: 1.2 }}>Cody</Typography>
          <Typography variant="caption" color="text.secondary">SmartSpend assistant</Typography>
        </Box>
        <Tooltip title="New chat">
          <IconButton aria-label="New chat" onClick={startNewChat} disabled={sending}>
            <AddCommentOutlinedIcon fontSize="small" />
          </IconButton>
        </Tooltip>
        <Tooltip title={`Close (Esc or ${SHORTCUT_LABEL})`}>
          <IconButton aria-label="Close Cody" onClick={onClose}>
            <CloseIcon fontSize="small" />
          </IconButton>
        </Tooltip>
      </Stack>

      <Stack ref={listRef} spacing={1.5} sx={{ flex: 1, overflowY: "auto", p: 2 }} aria-live="polite">
        {loading && <CircularProgress size={24} sx={{ alignSelf: "center", mt: 2 }} />}
        {!loading && messages.length === 0 && (
          <Box>
            <Typography variant="body2" sx={{ mb: 1.5 }}>
              Hi! I'm <b>Cody</b>. Ask me about your spending, or how to do something in SmartSpend.
            </Typography>
            <Stack direction="row" sx={{ flexWrap: "wrap", gap: 0.75 }}>
              {STARTERS.map((s) => (
                <Chip key={s} label={s} size="small" variant="outlined" onClick={() => ask(s)} />
              ))}
            </Stack>
          </Box>
        )}
        {messages.map((m, i) => (
          <Stack key={m.id ?? `pending-${i}`} spacing={1.5}>
            <UserBubble text={m.text} />
            {!m.pending && <CodyReply message={m} onAsk={ask} onFeedback={feedback} />}
          </Stack>
        ))}
        {sending && (
          <Typography variant="caption" color="text.secondary" sx={{ pl: 4.5 }}>Cody is thinking…</Typography>
        )}
      </Stack>

      {error && <Alert severity="warning" onClose={() => setError("")} sx={{ mx: 2, mb: 1 }}>{error}</Alert>}

      <Box
        component="form"
        onSubmit={(e) => {
          e.preventDefault();
          ask(input);
        }}
        sx={{ display: "flex", gap: 1, p: 1.5, borderTop: 1, borderColor: "divider" }}
      >
        <TextField
          inputRef={inputRef}
          value={input}
          onChange={(e) => setInput(e.target.value)}
          placeholder="Ask Cody…"
          size="small"
          fullWidth
          autoComplete="off"
          slotProps={{ htmlInput: { maxLength: 500, "aria-label": "Ask Cody" } }}
        />
        <IconButton type="submit" color="primary" aria-label="Send" disabled={!input.trim() || sending}>
          <SendIcon />
        </IconButton>
      </Box>
    </Paper>
  );
}
