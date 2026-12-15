// Apply the saved theme before first paint to avoid a light/dark flash. A file, not an inline
// script, so the hosted site's Content-Security-Policy can be script-src 'self' (P7 7.5).
try {
  const t = localStorage.getItem('rootline.theme') || 'system'
  const dark = t === 'dark' || (t === 'system' && matchMedia('(prefers-color-scheme: dark)').matches)
  document.documentElement.classList.toggle('dark', dark)
} catch {
  // storage or matchMedia unavailable: the light theme stays
}
