import { StrictMode } from "react";
import { createRoot } from "react-dom/client";
import App from "./App";
// Space Mono is bundled locally (no network fetch at runtime) so offline
// local dev renders the real typeface: docs/ui-decisions.md.
import "@fontsource/space-mono/400.css";
import "@fontsource/space-mono/700.css";
import "./app.css";

createRoot(document.getElementById("root")!).render(
  <StrictMode>
    <App />
  </StrictMode>,
);
