import { useEffect, useRef, useState } from "react";
import { Link as RouterLink, NavLink, Outlet, useLocation, useNavigate } from "react-router-dom";
import {
  AppBar,
  Autocomplete,
  Avatar,
  Box,
  ButtonBase,
  Collapse,
  Divider,
  IconButton,
  InputAdornment,
  Menu,
  MenuItem,
  Stack,
  Switch,
  TextField,
  Tooltip,
  Typography,
} from "@mui/material";
import AccountCircle from "@mui/icons-material/AccountCircle";
import LightModeIcon from "@mui/icons-material/LightMode";
import DarkModeIcon from "@mui/icons-material/DarkMode";
import ChevronLeftIcon from "@mui/icons-material/ChevronLeft";
import ChevronRightIcon from "@mui/icons-material/ChevronRight";
import ExpandLessIcon from "@mui/icons-material/ExpandLess";
import ExpandMoreIcon from "@mui/icons-material/ExpandMore";
import SearchIcon from "@mui/icons-material/Search";
import { useAuth } from "../auth/AuthContext";
import { useColorMode } from "../theme/ColorModeContext";
import { getVisibleNavItems } from "../navConfig";
import CodyLauncher from "../components/cody/CodyLauncher";
import logoLight from "../assets/smartspend-logo-light.png";
import logoDark from "../assets/smartspend-logo-dark.png";

// Shell dimensions from Wireframe/SmartSpend Layout Wireframe.html.
const NAVBAR_HEIGHT = 64;
const FOOTER_HEIGHT = 52;
const drawerWidth = 248;
const collapsedWidth = 72;
const COLLAPSE_STORAGE_KEY = "smartspend_drawer_collapsed";
const APP_VERSION = "1.0";

// Among a group's children, the active one is whichever `to` is the longest
// matching prefix of the current path — so "/app/account/groups/5" resolves
// to "User Groups" rather than also matching the shorter "/app/account" (Users).
function activeChildTo(pathname, children) {
  const matches = children.filter(
    (child) => pathname === child.to || pathname.startsWith(`${child.to}/`)
  );
  matches.sort((a, b) => b.to.length - a.to.length);
  return matches[0]?.to;
}

// Flatten the visible menu into searchable page entries for the navbar search.
function searchablePages(navItems) {
  return navItems.flatMap((item) =>
    item.children
      ? item.children.map((child) => ({ label: child.label, group: item.label, to: child.to }))
      : [{ label: item.label, group: "", to: item.to }]
  );
}

function BrandMark({ size }) {
  return (
    <Box
      aria-hidden="true"
      sx={{
        width: size,
        height: size,
        borderRadius: "50%",
        bgcolor: "#0F74C5",
        position: "relative",
        overflow: "hidden",
        flex: "none",
        "&::after": {
          content: '""',
          position: "absolute",
          inset: 0,
          bgcolor: "#1BD79E",
          clipPath: "polygon(50% 50%, 100% 0, 100% 100%)",
        },
      }}
    />
  );
}

function NavSearch({ pages }) {
  const navigate = useNavigate();
  const inputRef = useRef(null);
  const [inputValue, setInputValue] = useState("");

  // Ctrl/Cmd + K focuses the search from anywhere.
  useEffect(() => {
    function onKeyDown(e) {
      if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === "k") {
        e.preventDefault();
        inputRef.current?.focus();
      }
    }
    document.addEventListener("keydown", onKeyDown);
    return () => document.removeEventListener("keydown", onKeyDown);
  }, []);

  return (
    <Autocomplete
      options={pages}
      value={null}
      inputValue={inputValue}
      onInputChange={(_, value) => setInputValue(value)}
      onChange={(_, page) => {
        if (page) {
          navigate(page.to);
          setInputValue("");
          inputRef.current?.blur();
        }
      }}
      getOptionLabel={(page) => page.label}
      isOptionEqualToValue={(a, b) => a.to === b.to}
      filterOptions={(options, { inputValue: q }) => {
        const needle = q.trim().toLowerCase();
        if (!needle) return options;
        return options.filter((o) => `${o.group} ${o.label}`.toLowerCase().includes(needle));
      }}
      renderOption={({ key, ...props }, page) => (
        <Box component="li" key={key} {...props}>
          <Box>
            <Typography variant="body2">{page.label}</Typography>
            {page.group && (
              <Typography variant="caption" color="text.secondary">
                {page.group}
              </Typography>
            )}
          </Box>
        </Box>
      )}
      blurOnSelect
      clearOnBlur
      handleHomeEndKeys
      noOptionsText="No matching pages"
      sx={{ flex: "0 1 520px", minWidth: 180, display: { xs: "none", sm: "block" } }}
      renderInput={(params) => (
        <TextField
          {...params}
          inputRef={inputRef}
          placeholder="Search pages — transactions, accounts, reports…"
          size="small"
          slotProps={{
            htmlInput: { ...params.slotProps.htmlInput, "aria-label": "Search pages" },
            input: {
              ...params.slotProps.input,
              startAdornment: (
                <InputAdornment position="start">
                  <SearchIcon fontSize="small" />
                </InputAdornment>
              ),
              endAdornment: (
                <Box
                  component="kbd"
                  sx={{
                    fontFamily: "'IBM Plex Mono', monospace",
                    fontSize: 11,
                    color: "text.secondary",
                    border: 1,
                    borderColor: "divider",
                    borderRadius: "5px",
                    px: 0.75,
                    py: 0.25,
                    mr: 0.5,
                    whiteSpace: "nowrap",
                    lineHeight: 1.4,
                  }}
                >
                  Ctrl K
                </Box>
              ),
              sx: { height: 40, borderRadius: "10px", bgcolor: "background.paper", pr: "8px !important" },
            },
          }}
        />
      )}
    />
  );
}

export default function MainLayout() {
  const { user, logout } = useAuth();
  const { mode, toggleColorMode } = useColorMode();
  const navigate = useNavigate();
  const location = useLocation();
  const [anchorEl, setAnchorEl] = useState(null);
  const [collapsed, setCollapsed] = useState(
    () => localStorage.getItem(COLLAPSE_STORAGE_KEY) === "1"
  );
  const navItems = getVisibleNavItems(user);
  const [openGroups, setOpenGroups] = useState(() => {
    const initial = {};
    navItems.forEach((item) => {
      if (item.children && activeChildTo(location.pathname, item.children)) {
        initial[item.label] = true;
      }
    });
    return initial;
  });

  function handleLogout() {
    setAnchorEl(null);
    logout();
    navigate("/", { replace: true });
  }

  function toggleCollapsed() {
    setCollapsed((prev) => {
      const next = !prev;
      localStorage.setItem(COLLAPSE_STORAGE_KEY, next ? "1" : "0");
      return next;
    });
  }

  function handleGroupClick(label) {
    if (collapsed) {
      toggleCollapsed();
      setOpenGroups((prev) => ({ ...prev, [label]: true }));
    } else {
      setOpenGroups((prev) => ({ ...prev, [label]: !prev[label] }));
    }
  }

  // Sidebar item per the wireframe: 46px rows, 10px radius; the active page
  // gets a card-coloured pill with a 3px primary bar on its left edge.
  const navItemSx = (active, nested = false) => ({
    display: "flex",
    alignItems: "center",
    justifyContent: collapsed ? "center" : "flex-start",
    gap: "14px",
    width: "100%",
    minHeight: 46,
    px: "14px",
    pl: nested && !collapsed ? "28px" : "14px",
    borderRadius: "10px",
    boxSizing: "border-box",
    fontSize: 15,
    textAlign: "left",
    color: "text.primary",
    "&:hover": { bgcolor: "shell.navHover" },
    "& .nav-icon": { display: "flex", color: "text.secondary", "& svg": { fontSize: 20 } },
    ...(active && {
      bgcolor: "background.paper",
      color: "shell.activeText",
      fontWeight: 600,
      boxShadow: (theme) => `inset 3px 0 0 ${theme.palette.primary.main}`,
      "&:hover": { bgcolor: "background.paper" },
      "& .nav-icon": { display: "flex", color: "primary.main", "& svg": { fontSize: 20 } },
    }),
  });

  function isLeafActive(to) {
    return location.pathname === to || location.pathname.startsWith(`${to}/`);
  }

  return (
    <Box sx={{ display: "flex", flexDirection: "column", height: "100dvh", bgcolor: "shell.chrome" }}>
      {/* ① Navbar */}
      <AppBar position="static" elevation={0} sx={{ flex: "none" }}>
        <Box
          sx={{
            height: NAVBAR_HEIGHT,
            display: "flex",
            alignItems: "center",
            justifyContent: "space-between",
            gap: 2,
            pl: 3,
            pr: 2.5,
          }}
        >
          <Box component={RouterLink} to="/app" sx={{ display: "flex", alignItems: "center", lineHeight: 0, flex: "none" }}>
            <Box component="img" src={mode === "dark" ? logoDark : logoLight} alt="SmartSpend" sx={{ height: 30, width: "auto" }} />
          </Box>

          <NavSearch pages={searchablePages(navItems)} />

          <Stack direction="row" spacing={1.75} sx={{ alignItems: "center", flex: "none" }}>
            <Stack direction="row" spacing={0.5} sx={{ alignItems: "center", color: "text.secondary" }}>
              <LightModeIcon fontSize="small" />
              <Tooltip title={mode === "dark" ? "Switch to light mode" : "Switch to dark mode"}>
                <Switch
                  checked={mode === "dark"}
                  onChange={toggleColorMode}
                  color="default"
                  size="small"
                  inputProps={{ "aria-label": "Toggle dark mode" }}
                />
              </Tooltip>
              <DarkModeIcon fontSize="small" />
            </Stack>
            <IconButton aria-label="Account menu" onClick={(e) => setAnchorEl(e.currentTarget)} sx={{ p: 0 }}>
              <Avatar
                src={user?.profile_photo ? `data:image/png;base64,${user.profile_photo}` : undefined}
                sx={{ width: 36, height: 36, border: 2, borderColor: "background.paper" }}
              >
                <AccountCircle />
              </Avatar>
            </IconButton>
            <Menu anchorEl={anchorEl} open={Boolean(anchorEl)} onClose={() => setAnchorEl(null)}>
              <MenuItem disabled>{user?.full_name || user?.username}</MenuItem>
              <Divider />
              <MenuItem onClick={handleLogout}>Logout</MenuItem>
            </Menu>
          </Stack>
        </Box>
      </AppBar>

      {/* Middle band: sidebar + content canvas */}
      <Box sx={{ display: "flex", flex: 1, minHeight: 0 }}>
        {/* ② Sidebar */}
        <Box
          component="nav"
          aria-label="Main"
          sx={{
            width: collapsed ? collapsedWidth : drawerWidth,
            flex: "none",
            overflowX: "hidden",
            overflowY: "auto",
            whiteSpace: "nowrap",
            px: 1.5,
            pt: 0.5,
            pb: 2,
            boxSizing: "border-box",
            display: "flex",
            flexDirection: "column",
            gap: 0.5,
            transition: (theme) =>
              theme.transitions.create("width", {
                easing: theme.transitions.easing.sharp,
                duration: theme.transitions.duration.enteringScreen,
              }),
          }}
        >
          {navItems.map((item) => {
            if (!item.children) {
              return (
                <Tooltip key={item.to} title={collapsed ? item.label : ""} placement="right">
                  <ButtonBase component={NavLink} to={item.to} sx={navItemSx(isLeafActive(item.to))}>
                    <span className="nav-icon">{item.icon}</span>
                    {!collapsed && <Box sx={{ flex: 1 }}>{item.label}</Box>}
                  </ButtonBase>
                </Tooltip>
              );
            }

            const activeTo = activeChildTo(location.pathname, item.children);
            const isOpen = Boolean(openGroups[item.label]);

            return (
              <Box key={item.label} sx={{ display: "flex", flexDirection: "column", gap: 0.5 }}>
                <Tooltip title={collapsed ? item.label : ""} placement="right">
                  <ButtonBase
                    onClick={() => handleGroupClick(item.label)}
                    aria-expanded={collapsed ? undefined : isOpen}
                    sx={{
                      ...navItemSx(collapsed && Boolean(activeTo)),
                      ...(!collapsed && activeTo && { fontWeight: 600 }),
                    }}
                  >
                    <span className="nav-icon">{item.icon}</span>
                    {!collapsed && (
                      <>
                        <Box sx={{ flex: 1 }}>{item.label}</Box>
                        {isOpen ? <ExpandLessIcon fontSize="small" /> : <ExpandMoreIcon fontSize="small" />}
                      </>
                    )}
                  </ButtonBase>
                </Tooltip>
                <Collapse in={isOpen && !collapsed} timeout="auto" unmountOnExit>
                  <Box sx={{ display: "flex", flexDirection: "column", gap: 0.5 }}>
                    {item.children.map((child) => (
                      <ButtonBase
                        key={child.to}
                        component={NavLink}
                        to={child.to}
                        sx={navItemSx(child.to === activeTo, true)}
                      >
                        <span className="nav-icon">{child.icon}</span>
                        <Box sx={{ flex: 1, overflow: "hidden", textOverflow: "ellipsis" }}>{child.label}</Box>
                      </ButtonBase>
                    ))}
                  </Box>
                </Collapse>
              </Box>
            );
          })}

          {/* Collapse toggle, pinned under the menu list */}
          <Box
            sx={{
              mt: 1,
              pt: 1.25,
              px: 0.5,
              borderTop: 1,
              borderColor: "shell.border",
              display: "flex",
              justifyContent: collapsed ? "center" : "flex-end",
            }}
          >
            <IconButton
              onClick={toggleCollapsed}
              aria-label={collapsed ? "Expand sidebar" : "Collapse sidebar"}
              aria-expanded={!collapsed}
              size="small"
              sx={{ width: 32, height: 32, borderRadius: "8px", "&:hover": { bgcolor: "shell.navHover" } }}
            >
              {collapsed ? <ChevronRightIcon fontSize="small" /> : <ChevronLeftIcon fontSize="small" />}
            </IconButton>
          </Box>
        </Box>

        {/* Content canvas, inset inside the shell */}
        <Box
          component="main"
          sx={{
            flex: 1,
            minWidth: 0,
            overflow: "auto",
            bgcolor: "shell.canvas",
            borderRadius: "20px",
            mr: 1.5,
            px: { xs: 2, sm: 4 },
            pt: 3.5,
            pb: 4.5,
            boxSizing: "border-box",
            boxShadow: "0 1px 2px rgba(25, 32, 41, 0.06)",
          }}
        >
          <Outlet />
        </Box>
      </Box>

      {/* ③ Footer */}
      <Box
        component="footer"
        sx={{
          flex: "none",
          minHeight: FOOTER_HEIGHT,
          display: "flex",
          flexWrap: "wrap",
          alignItems: "center",
          justifyContent: "space-between",
          gap: "12px 24px",
          px: 3,
          py: 1.25,
          boxSizing: "border-box",
          fontSize: 13,
          color: "text.secondary",
        }}
      >
        <Stack direction="row" spacing={1.25} sx={{ alignItems: "center" }}>
          <BrandMark size={16} />
          <span>© {new Date().getFullYear()} SmartSpend</span>
        </Stack>
        <Box sx={{ fontFamily: "'IBM Plex Mono', monospace", fontSize: 12 }}>v{APP_VERSION}</Box>
      </Box>

      <CodyLauncher top={NAVBAR_HEIGHT + 8} />
    </Box>
  );
}
