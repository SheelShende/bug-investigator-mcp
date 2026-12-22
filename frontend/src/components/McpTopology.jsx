import { Cpu, Terminal, GitBranch, Database, ShieldCheck } from "lucide-react";

const NODES = [
  { key: "logs", label: "Logs MCP", icon: Terminal, y: 26, color: "#f59e0b" },
  { key: "github", label: "GitHub MCP", icon: GitBranch, y: 74, color: "#a78bfa" },
  { key: "db", label: "Database MCP", icon: Database, y: 122, color: "#10b981" },
];

export default function McpTopology({
  projectStatus,
  booting,
  activeServer,
  activeTool,
  traces,
}) {
  const serverTools = projectStatus?.servers || {};

  const getServerStats = (key) => {
    const serverTraces = traces.filter((t) => t.server === key);
    const completed = serverTraces.filter((t) => typeof t.durationMs === "number");
    const lastMs = completed.length ? completed[completed.length - 1].durationMs : null;
    return { count: serverTraces.length, lastMs };
  };

  return (
    <div className="topology-bar">
      <div className="topology-meta">
        <div className="topology-title">
          <span className={`live-dot ${activeServer ? "pulsing" : projectStatus ? "ready" : ""}`} />
          <span>MCP Runtime Topology</span>
          {activeTool && (
            <code className="topology-active-call">
              {activeServer} → {activeTool}()
            </code>
          )}
        </div>
        <div className="guardrail-pill" title="Strict read-only DB transactions, scoped PAT, and log secret scrubbing">
          <ShieldCheck size={12} />
          <span>READ-ONLY · SECRETS SCRUBBED</span>
        </div>
      </div>

      <div className="topology-graph">
        {/* Left Node: Gemini Orchestrator */}
        <div className={`topo-hub ${activeServer ? "is-active" : ""}`}>
          <div className="topo-hub-icon">
            <Cpu size={16} />
          </div>
          <div className="topo-hub-text">
            <strong>Gemini Orchestrator</strong>
            <span>
              {booting
                ? "Booting stdio transports..."
                : projectStatus
                ? `${projectStatus.total_tools} tools · stdio`
                : "Offline"}
            </span>
          </div>
        </div>

        {/* Center Animated SVG Connectors */}
        <svg className="topo-svg" viewBox="0 0 220 148" preserveAspectRatio="none" aria-hidden="true">
          {NODES.map((node) => {
            const isFiring = activeServer === node.key;
            const hasFired = traces.some((t) => t.server === node.key);
            const pathD = `M 0 74 C 90 74, 120 ${node.y}, 220 ${node.y}`;

            return (
              <g key={node.key}>
                <path
                  d={pathD}
                  fill="none"
                  stroke={isFiring ? node.color : hasFired ? "rgba(255,255,255,0.2)" : "rgba(255,255,255,0.08)"}
                  strokeWidth={isFiring ? 2 : 1.25}
                  strokeDasharray={isFiring ? "none" : "4 4"}
                  className="topo-path-base"
                />
                {isFiring && (
                  <path
                    d={pathD}
                    fill="none"
                    stroke={node.color}
                    strokeWidth="2.5"
                    strokeLinecap="round"
                    className="topo-beam"
                  />
                )}
              </g>
            );
          })}
        </svg>

        {/* Right Nodes: 3 Isolated MCP Servers */}
        <div className="topo-servers">
          {NODES.map((node) => {
            const Icon = node.icon;
            const tools = serverTools[node.key] || [];
            const isConnected = tools.length > 0;
            const isFiring = activeServer === node.key;
            const { count, lastMs } = getServerStats(node.key);

            const targetHint =
              node.key === "logs"
                ? projectStatus?.log_provider || "logs"
                : node.key === "github"
                ? projectStatus?.github_repo?.split("/")[1] || "repo"
                : projectStatus?.db_type || "sql";

            return (
              <div
                key={node.key}
                className={`topo-node srv-${node.key} ${isFiring ? "is-firing" : ""} ${
                  count > 0 ? "has-activity" : ""
                }`}
              >
                <div className="topo-node-left">
                  <span className={`node-led ${isConnected ? "on" : ""}`} />
                  <Icon size={13} className="topo-node-icon" />
                  <span className="topo-node-name">{node.label}</span>
                  <span className="topo-node-tag">{targetHint}</span>
                </div>
                <div className="topo-node-right">
                  {lastMs !== null && <span className="topo-metric">{lastMs}ms</span>}
                  <span className="topo-count">
                    {count > 0 ? `${count} call${count > 1 ? "s" : ""}` : `${tools.length} tools`}
                  </span>
                </div>
              </div>
            );
          })}
        </div>
      </div>
    </div>
  );
}