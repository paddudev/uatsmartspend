// Keyboard shortcut that opens and closes Cody (handled in CodyLauncher).
const IS_MAC = typeof navigator !== "undefined" && /Mac|iPhone|iPad/.test(navigator.platform || navigator.userAgent);

export const SHORTCUT_LABEL = IS_MAC ? "⌘/" : "Ctrl+/";
