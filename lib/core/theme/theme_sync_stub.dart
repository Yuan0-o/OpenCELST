/// Returns the initial Web theme preference (`'dark'`, `'light'`, `'system'`, or `null`).
String? readInitialWebThemePreference() => null;

/// Persists theme preference to Web cookie + localStorage (no-op on native platforms).
void persistWebThemePreference(String mode) {}

/// Updates document `data-theme`, `color-scheme`, `html`/`body` background,
/// and `<meta name="theme-color">` (no-op on native platforms).
void applyWebThemeDocument({required bool isDark}) {}

/// Returns `true` when the browser reports `prefers-reduced-transparency: reduce`.
bool readPrefersReducedTransparency() => false;
