import { useEffect, useState } from "react";
import { Fab, Tooltip, Zoom } from "@mui/material";
import SmartToyOutlinedIcon from "@mui/icons-material/SmartToyOutlined";
import { useAuth } from "../../auth/AuthContext";
import { hasCapability } from "../../navConfig";
import CodyPanel from "./CodyPanel";
import { SHORTCUT_LABEL } from "./shortcut";

const OPEN_STORAGE_KEY = "smartspend_cody_open";

// Cody's round button at the bottom right of every /app page; opens the chat panel on the right.
export default function CodyLauncher({ top }) {
  const { user } = useAuth();
  const [open, setOpen] = useState(() => localStorage.getItem(OPEN_STORAGE_KEY) === "1");

  const allowed = hasCapability(user, "use_cody");

  useEffect(() => {
    localStorage.setItem(OPEN_STORAGE_KEY, open ? "1" : "0");
  }, [open]);

  // Ctrl+/ (⌘/ on a Mac) opens or closes Cody from anywhere in the app.
  useEffect(() => {
    if (!allowed) return undefined;
    function onKeyDown(e) {
      if (e.key === "/" && (e.ctrlKey || e.metaKey) && !e.altKey) {
        e.preventDefault();
        setOpen((value) => !value);
      }
    }
    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, [allowed]);

  if (!allowed) return null;

  return (
    <>
      {open && <CodyPanel top={top} onClose={() => setOpen(false)} />}
      <Zoom in={!open}>
        <Tooltip title={`Ask Cody (${SHORTCUT_LABEL})`} placement="left">
          <Fab
            color="primary"
            aria-label="Ask Cody"
            onClick={() => setOpen(true)}
            sx={{ position: "fixed", bottom: 24, right: 24, zIndex: (theme) => theme.zIndex.drawer + 2 }}
          >
            <SmartToyOutlinedIcon />
          </Fab>
        </Tooltip>
      </Zoom>
    </>
  );
}
