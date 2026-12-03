import { useCallback, useEffect, useState } from "react";
import { ApiError, fetchSession, logout } from "./api";
import Login from "./Login";
import Workspace from "./Workspace";
import type { SessionInfo } from "./types";

type SessionState =
  | { phase: "loading" }
  | { phase: "anonymous" }
  | { phase: "ready"; session: SessionInfo };

export default function App() {
  const [state, setState] = useState<SessionState>({ phase: "loading" });
  const [notice, setNotice] = useState<string | null>(null);

  useEffect(() => {
    fetchSession()
      .then((session) => setState({ phase: "ready", session }))
      .catch((error: unknown) => {
        setState({ phase: "anonymous" });
        if (error instanceof ApiError && error.status === 0) {
          setNotice(error.message);
        }
      });
  }, []);

  const handleLogin = useCallback((session: SessionInfo) => {
    setNotice(null);
    setState({ phase: "ready", session });
  }, []);

  const handleSessionLost = useCallback((reason: string) => {
    setNotice(reason);
    setState({ phase: "anonymous" });
  }, []);

  const handleLogout = useCallback(() => {
    logout()
      .then((result) => {
        if (result.access_logout_url) {
          // Deployed behind Cloudflare Access there are two session
          // layers: the Worker session (cleared by the call above) and
          // the Access session at the edge, which only its own logout
          // endpoint can end.
          window.location.assign(result.access_logout_url);
        }
      })
      .catch(() => {
        // The cookie clear is best-effort; the client forgets the session
        // regardless and the server rejects the old token on expiry.
      });
    setNotice("Logged out.");
    setState({ phase: "anonymous" });
  }, []);

  if (state.phase === "loading") {
    return <div className="app-loading">Checking session…</div>;
  }

  if (state.phase === "anonymous") {
    return <Login notice={notice} onLogin={handleLogin} />;
  }

  const { user, demo_mode } = state.session;
  return (
    <div className="app">
      {demo_mode && (
        <div className="demo-bar" role="note">
          <span>
            <strong>Demo mode</strong> · signed in as a seeded user (local
            development only). Configuring Okta sign-in disables this.
          </span>
        </div>
      )}
      <header className="app-header">
        <div className="app-title">
          <h1>Program Copilot</h1>
          <span className="app-subtitle">
            Grounded program status, dependencies, and schedule what-ifs
          </span>
        </div>
        <div className="app-session">
          <span className="app-user">
            {user.name}
            <span className={`badge badge-role badge-role-${user.role}`}>
              {user.role}
            </span>
          </span>
          <button className="btn btn-quiet" onClick={handleLogout}>
            Log out
          </button>
        </div>
      </header>
      {/* Keyed by identity: workspace state (chat transcript, evidence
          inspector, echoed follow-up context, board cache, scenario
          builder, proposal selection) must never survive a session boundary
          into another user's session. Today Workspace also unmounts while
          the login screen shows; the key keeps the guarantee even if a
          future layout renders it across a session change. Pinned by
          App.test.tsx. */}
      <Workspace key={user.id} user={user} onSessionLost={handleSessionLost} />
    </div>
  );
}
