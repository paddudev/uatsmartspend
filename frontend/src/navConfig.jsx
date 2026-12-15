import DashboardIcon from "@mui/icons-material/Dashboard";
import PeopleIcon from "@mui/icons-material/People";
import PersonIcon from "@mui/icons-material/Person";
import GroupsIcon from "@mui/icons-material/Groups";
import TuneIcon from "@mui/icons-material/Tune";
import LayersIcon from "@mui/icons-material/Layers";
import CategoryIcon from "@mui/icons-material/Category";
import Inventory2Icon from "@mui/icons-material/Inventory2";
import ReceiptLongIcon from "@mui/icons-material/ReceiptLong";
import UploadFileIcon from "@mui/icons-material/UploadFile";
import AssessmentIcon from "@mui/icons-material/Assessment";
import PublicIcon from "@mui/icons-material/Public";
import FlagIcon from "@mui/icons-material/Flag";
import MapIcon from "@mui/icons-material/Map";
import LocationCityIcon from "@mui/icons-material/LocationCity";
import MarkunreadMailboxIcon from "@mui/icons-material/MarkunreadMailbox";
import ShowChartIcon from "@mui/icons-material/ShowChart";
import CandlestickChartIcon from "@mui/icons-material/CandlestickChart";
import SmartToyOutlinedIcon from "@mui/icons-material/SmartToyOutlined";
import SchoolOutlinedIcon from "@mui/icons-material/SchoolOutlined";

// Each leaf's `capability` must match a capabilitymaster.name the user's
// usergroup can be granted (e.g. "get_user"). A leaf with no `capability`
// is always visible once logged in. Keep this as the single source of
// truth for both the drawer (MainLayout) and route guards (App.jsx) so
// the two can't drift apart.
export const navItems = [
  { label: "Dashboard", to: "/app/dashboard", icon: <DashboardIcon />, capability: "get_dashboard" },
  {
    label: "Account",
    icon: <PeopleIcon />,
    children: [
      { label: "Users", to: "/app/account", icon: <PersonIcon />, capability: "get_user" },
      { label: "User Groups", to: "/app/account/groups", icon: <GroupsIcon />, capability: "get_usergroup" },
    ],
  },
  {
    label: "Master",
    icon: <TuneIcon />,
    children: [
      { label: "Common Master", to: "/app/master/common", icon: <LayersIcon />, capability: "get_common_master" },
      { label: "Category Master", to: "/app/master/category", icon: <CategoryIcon />, capability: "get_category_master" },
      { label: "Products & Services", to: "/app/master/products", icon: <Inventory2Icon />, capability: "get_productandservices" },
    ],
  },
  {
    label: "Transaction",
    icon: <ReceiptLongIcon />,
    children: [
      { label: "Transactions", to: "/app/transaction", icon: <ReceiptLongIcon />, capability: "get_transactions" },
      { label: "Upload Bill", to: "/app/transaction/bill-upload", icon: <UploadFileIcon />, capability: "post_bill" },
    ],
  },
  {
    label: "Markets",
    icon: <ShowChartIcon />,
    children: [
      { label: "Trade Signals", to: "/app/markets/signals", icon: <CandlestickChartIcon />, capability: "get_market_signals" },
    ],
  },
  {
    label: "Cody",
    icon: <SmartToyOutlinedIcon />,
    children: [
      { label: "Cody Training", to: "/app/cody/training", icon: <SchoolOutlinedIcon />, capability: "manage_cody" },
    ],
  },
  {
    label: "Reports",
    icon: <AssessmentIcon />,
    children: [
      {
        label: "Category Wise Transactions",
        to: "/app/reports/category-wise-transactions",
        icon: <AssessmentIcon />,
        capability: "get_reports",
      },
    ],
  },
  {
    label: "Geography",
    icon: <PublicIcon />,
    children: [
      { label: "Pincode", to: "/app/geography/pincode", icon: <MarkunreadMailboxIcon />, capability: "get_pincode" },
      { label: "District", to: "/app/geography/district", icon: <LocationCityIcon />, capability: "get_district" },
      { label: "State/Province", to: "/app/geography/state", icon: <MapIcon />, capability: "get_state" },
      { label: "Country", to: "/app/geography/country", icon: <FlagIcon />, capability: "get_country" },
    ],
  },
];

export function hasCapability(user, capability) {
  if (!capability) return true;
  return Boolean(user?.capabilities?.includes(capability));
}

export function getVisibleNavItems(user) {
  return navItems
    .map((item) => {
      if (item.children) {
        const visibleChildren = item.children.filter((child) => hasCapability(user, child.capability));
        return visibleChildren.length ? { ...item, children: visibleChildren } : null;
      }
      return hasCapability(user, item.capability) ? item : null;
    })
    .filter(Boolean);
}

export function firstAccessiblePath(user) {
  const [first] = getVisibleNavItems(user);
  if (!first) return null;
  return first.to || first.children?.[0]?.to || null;
}
