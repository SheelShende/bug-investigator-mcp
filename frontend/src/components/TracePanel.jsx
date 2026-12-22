import { useState } from "react";
import {
  Terminal,
  GitBranch,
  Database,
  ChevronDown,
  ChevronRight,
  CheckCircle2,
  Loader2,
  AlertCircle,
  Cpu,
  Clock,
  Activity,
} from "lucide-react";

const SERVER_META = {
  logs: { label: "Logs", icon: Terminal, cls: "srv-logs" },
  github: { label: "GitHub", icon: GitBranch, cls: "srv-github" },
  db: { label: "Database", icon: Database, cls: "srv-db" },
  router: { label: "Router", icon: Cpu, cls: "srv-router" },
};

function parseMarkdownTable(raw) {
  const lines = raw.split("\n").map((l) => l.trim());
  const tableLines = [];
  const footerLines = [];
  let inTable = false;

  for (const line of lines) {
    if (line.startsWith("|") && line.endsWith("|")) {
      inTable = true;
      tableLines.push(line);
    } else if (inTable && line) {
      footerLines.push(line);
    }
  }

  if (tableLines.length < 3) return null;
  const splitRow = (row) =>
    row
      .slice(1, -1)
      .split("|")
      .map((cell) => cell.trim());

  const headers = splitRow(tableLines[0]);
  const separator = tableLines[1];
  if (!/^[\|\-\s:]+$/.test(separator)) return null;

  const rows = tableLines.slice(2).map(splitRow);
  return { headers, rows, footer: footerLines.join(" ") };
}

function RichOutput({ tool, server, output }) {
  if (!output) return null;

  // 1. Git Diff Renderer
  if (tool === "get_commit_diff") {
    const lines = output.split("\n");
    return (
      <div className="rich-diff">
        {lines.map((line, idx) => {
          let kind = "ctx";
          if (line.startsWith("+") && !line.startsWith("+++")) kind = "add";
          else if (line.startsWith("-") && !line.startsWith("---")) kind = "del";
          else if (line.startsWith("@@")) kind = "hunk";
          else if (line.startsWith("File:") || line.startsWith("Commit:") || line.startsWith("Message:")) {
            kind = "meta";
          }
          return (
            <div key={idx} className={`diff-line diff-${kind}`}>
              <span className="diff-gutter">{idx + 1}</span>
              <span className="diff-text">{line || " "}</span>
            </div>
          );
        })}
      </div>
    );
  }

  // 2. SQL Query Data Grid Renderer
  if (tool === "run_read_only_query") {
    const parsed = parseMarkdownTable(output);
    if (parsed) {
      return (
        <div className="rich-table-wrap">
          <div className="rich-table-meta">
            <span>{parsed.rows.length} row{parsed.rows.length === 1 ? "" : "s"} returned</span>
            <span>READ-ONLY</span>
          </div>
          <div className="rich-table-scroll">
            <table className="rich-table">
              <thead>
                <tr>
                  {parsed.headers.map((h, i) => (
                    <th key={i}>{h}</th>
                  ))}
                </tr>
              </thead>
              <tbody>
                {parsed.rows.map((row, rIdx) => (
                  <tr key={rIdx}>
                    {row.map((cell, cIdx) => (
                      <td key={cIdx}>{cell}</td>
                    ))}
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
          {parsed.footer && <div className="rich-table-footer">{parsed.footer}</div>}
        </div>
      );
    }
  }

  // 3. Log & Traceback Highlighter
  if (server === "logs") {
    const lines = output.split("\n");
    return (
      <div className="rich-logs">
        {lines.map((line, idx) => {
          const isErr = /\b(ERROR|CRITICAL|Traceback|Exception|500|OperationalError)\b/i.test(line);
          const isWarn = !isErr && /\b(WARNING|WARN|404|401|403)\b/i.test(line);
          const isFile = /File ".*", line \d+/.test(line);
          const cls = isErr ? "log-err" : isFile ? "log-file" : isWarn ? "log-warn" : "log-info";
          return (
            <div key={idx} className={`log-line ${cls}`}>
              {line || " "}
            </div>
          );
        })}
      </div>
    );
  }

  return <pre className="rich-raw">{output}</pre>;
}

function TraceItem({ item, isLast }) {
  const [open, setOpen] = useState(item.tool === "get_commit_diff" || item.tool === "run_read_only_query");
  const meta = SERVER_META[item.server] || SERVER_META.router;
  const ServerIcon = meta.icon;

  return (
    <div className="timeline-row">
      <div className="timeline-rail">
        <div className={`timeline-dot ${meta.cls} ${item.status === "running" ? "running" : ""}`}>
          <ServerIcon size={11} />
        </div>
        {!isLast && <div className="timeline-line" />}
      </div>

      <div className={`trace-card ${meta.cls} ${item.status === "running" ? "is-running" : ""}`}>
        <button type="button" className="trace-card-head" onClick={() => setOpen((v) => !v)}>
          <div className="trace-head-left">
            <span className={`server-tag ${meta.cls}`}>{meta.label}</span>
            <code className="trace-tool-name">{item.tool}</code>
          </div>
          <div className="trace-head-right">
            {typeof item.durationMs === "number" && (
              <span className="latency-badge">
                <Clock size={10} />
                {item.durationMs}ms
              </span>
            )}
            <span className="hop-badge">#{item.hop}</span>
            {item.status === "running" ? (
              <Loader2 size={13} className="spin status-running" />
            ) : item.status === "error" ? (
              <AlertCircle size={13} className="status-error" />
            ) : (
              <CheckCircle2 size={13} className="status-done" />
            )}
            {open ? <ChevronDown size={13} /> : <ChevronRight size={13} />}
          </div>
        </button>

        {item.preview && !open && <div className="trace-preview">{item.preview}</div>}

        {open && (
          <div className="trace-body">
            {item.args && Object.keys(item.args).length > 0 && (
              <div className="trace-section">
                <span className="trace-label">Input Arguments</span>
                <pre className="rich-args">{JSON.stringify(item.args, null, 2)}</pre>
              </div>
            )}
            {item.output && (
              <div className="trace-section">
                <span className="trace-label">MCP Evidence</span>
                <RichOutput tool={item.tool} server={item.server} output={item.output} />
              </div>
            )}
          </div>
        )}
      </div>
    </div>
  );
}

export default function TracePanel({ traces, isStreaming }) {
  const totalMs = traces.reduce((acc, t) => acc + (t.durationMs || 0), 0);

  return (
    <aside className="trace-panel">
      <div className="drawer-header">
        <div className="drawer-title">
          <Activity size={14} />
          <span>Execution Telemetry</span>
        </div>
        <div className="drawer-stats">
          <span>{traces.length} calls</span>
          {totalMs > 0 && <span>{(totalMs / 1000).toFixed(2)}s</span>}
        </div>
      </div>

      <div className="panel-scroll">
        {traces.length === 0 ? (
          <div className="panel-empty">
            <div className="empty-icon-box">
              <Terminal size={18} />
            </div>
            <p>Awaiting tool invocations</p>
            <span>
              Each cross-server hop streams here with parsed diffs, SQL data grids, stack traces,
              and per-call latency.
            </span>
          </div>
        ) : (
          <div className="timeline-list">
            {traces.map((item, idx) => (
              <TraceItem key={item.id} item={item} isLast={idx === traces.length - 1 && !isStreaming} />
            ))}
          </div>
        )}
      </div>
    </aside>
  );
}