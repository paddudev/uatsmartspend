import { createContext, useContext, useEffect, useMemo, useState } from "react";
import { CssBaseline, ThemeProvider, createTheme } from "@mui/material";

const STORAGE_KEY = "smartspend_theme_mode";

const ColorModeContext = createContext(null);

function getInitialMode() {
  const stored = localStorage.getItem(STORAGE_KEY);
  if (stored === "light" || stored === "dark") {
    return stored;
  }
  return window.matchMedia?.("(prefers-color-scheme: dark)").matches ? "dark" : "light";
}

// Layout follows Wireframe/SmartSpend Layout Wireframe.html: navbar, sidebar
// and footer share one "chrome" surface that wraps an inset, lighter content
// "canvas"; cards on the canvas are flat white with a hairline border.
// Primary stays MUI's #1976d2 so buttons/links/charts are unchanged.
const SHELL = {
  light: {
    chrome: "#E2E7ED",
    canvas: "#F9FAFC",
    paper: "#FFFFFF",
    navHover: "#D6DBE3",
    border: "#DADEE3",
    activeText: "#0D3C73",
  },
  dark: {
    chrome: "#0F1217",
    canvas: "#171B21",
    paper: "#1F242C",
    navHover: "#232933",
    border: "#2C333D",
    activeText: "#90CAF9",
  },
};

function buildTheme(mode) {
  const shell = SHELL[mode];
  return createTheme({
    palette: {
      mode,
      primary: { main: "#1976d2" },
      background: { default: shell.chrome, paper: shell.paper },
      shell,
    },
    typography: {
      fontFamily: "'Space Grotesk', 'Helvetica', 'Arial', sans-serif",
    },
    components: {
      MuiAppBar: {
        styleOverrides: {
          root: ({ theme }) => ({
            backgroundColor: theme.palette.shell.chrome,
            color: theme.palette.text.primary,
          }),
        },
      },
      // Flat bordered cards for regular content surfaces; menus/dialogs keep
      // their higher-elevation shadows.
      MuiPaper: {
        styleOverrides: {
          root: { backgroundImage: "none" },
          elevation1: ({ theme }) => ({
            boxShadow: "none",
            border: `1px solid ${theme.palette.shell.border}`,
            borderRadius: 12,
          }),
        },
      },
    },
  });
}

export function ColorModeProvider({ children }) {
  const [mode, setMode] = useState(getInitialMode);

  const colorMode = useMemo(
    () => ({
      mode,
      toggleColorMode: () => {
        setMode((prev) => {
          const next = prev === "light" ? "dark" : "light";
          localStorage.setItem(STORAGE_KEY, next);
          return next;
        });
      },
    }),
    [mode]
  );

  const theme = useMemo(() => buildTheme(mode), [mode]);

  useEffect(() => {
    document.documentElement.style.colorScheme = mode;
  }, [mode]);

  return (
    <ColorModeContext.Provider value={colorMode}>
      <ThemeProvider theme={theme}>
        <CssBaseline />
        {children}
      </ThemeProvider>
    </ColorModeContext.Provider>
  );
}

export function useColorMode() {
  const ctx = useContext(ColorModeContext);
  if (!ctx) {
    throw new Error("useColorMode must be used within a ColorModeProvider");
  }
  return ctx;
}
