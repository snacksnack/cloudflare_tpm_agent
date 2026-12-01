import { useEffect, useState } from "react";

interface Health {
  ok: boolean;
  service: string;
  components: Record<string, boolean>;
}

export default function App() {
  const [health, setHealth] = useState<Health | null>(null);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    fetch("/api/health")
      .then((r) => r.json())
      .then(setHealth)
      .catch((e) => setError(String(e)));
  }, []);

  return (
    <main style={{ fontFamily: "system-ui, sans-serif", margin: "2rem auto", maxWidth: 640, padding: "0 1rem" }}>
      <h1>Program Copilot</h1>
      <p>
        Ask about program status, dependencies, and schedule what-ifs - grounded
        in real program data, with every change reviewed before it applies.
      </p>
      <h2>Backend health</h2>
      {error && <p role="alert">API unreachable: {error}</p>}
      {health ? (
        <ul>
          {Object.entries(health.components).map(([name, up]) => (
            <li key={name}>
              {name}: {up ? "bound" : "absent"}
            </li>
          ))}
        </ul>
      ) : (
        !error && <p>Checking /api/health…</p>
      )}
    </main>
  );
}
