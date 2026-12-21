import { useState } from "react";
import {
  Terminal,
  GitBranch,
  Database,
  FileText,
  ChevronDown,
  ChevronRight,
  Download,
  RefreshCw,
  CheckCircle2,
  Loader2,
  AlertCircle,
  Cpu,
} from "lucide-react";

const SERVER_META = {
  logs: { label: "Logs", icon: Terminal, cls: "srv-logs" },
  github: { label: "GitHub", icon: GitBranch, cls: "srv-github" },
  db: { label: "Database", icon: Database, cls: "srv-db" },
  router: { label: "Router", icon: Cpu, cls: "srv-router" },
};

function TraceItem({ item }) {
  const [open, setOpen] = useState(false);
  const meta = SERVER_META[item.server] || SERVER_META.router;
  const ServerIcon = meta.icon;

  return (
    <div className={`trace-card ${meta.cls} ${item.status === "running" ? "is-running" : ""}`}>
      <button type="button" className="trace-card-head" onClick={() => setOpen((v) => !v)}>
        <div className="trace-head-left">
          <span className={`server-chip ${meta.cls}`}>
            <ServerIcon size={12} />
            {meta.label}
          </span>
          <code className="trace-tool-name">{item.tool}</code>
        </div>
        <div className="trace-head-right">
          <span className="hop-badge">hop {item.hop}</span>
          {item.status === "running" ? (
            <Loader2 size={14} className="spin status-running" />
          ) : item.status === "error" ? (
            <AlertCircle size={14} className="status-error" />
          ) : (
            <CheckCircle2 size={14} className="status-done" />
          )}
          {open ? <ChevronDown size={14} /> : <ChevronRight size={14} />}
        </div>
      </button>

      {item.preview && !open && <div className="trace-preview">{item.preview}</div>}

      {open && (
        <div className="trace-body">
          <div className="trace-section">
            <span className="trace-label">Arguments</span>
            <pre>{JSON.stringify(item.args || {}, null, 2)}</pre>
          </div>
          {item.output && (
            <div className="trace-section">
              <span className="trace-label">MCP Output</span>
              <pre>{item.output}</pre>
            </div>
          )}
        </div>
      )}
    </div>
  );
}

export default function TracePanel({
  traces,
  reports,
  selectedReport,
  reportContent,
  loadingReports,
  onRefreshReports,
  onSelectReport,
  onDownloadReport,
}) {
  const [tab, setTab] = useState("trace");

  return (
    <aside className="trace-panel">
      <div className="panel-tabs">
        <button
          type="button"
          className={`panel-tab ${tab === "trace" ? "active" : ""}`}
          onClick={() => setTab("trace")}
        >
          <Terminal size={14} />
          MCP Trace
          <span className="count-pill">{traces.length}</span>
        </button>
        <button
          type="button"
          className={`panel-tab ${tab === "reports" ? "active" : ""}`}
          onClick={() => {
            setTab("reports");
            onRefreshReports();
          }}
        >
          <FileText size={14} />
          Reports
          <span className="count-pill">{reports.length}</span>
        </button>
      </div>

      {tab === "trace" ? (
        <div className="panel-scroll">
          {traces.length === 0 ? (
            <div className="panel-empty">
              <Terminal size={24} />
              <p>No tool calls yet</p>
              <span>
                Run an investigation on the left to watch Gemini hop across Logs, GitHub, and
                Database MCP servers in real time.
              </span>
            </div>
          ) : (
            <div className="trace-list">
              {traces.map((item) => (
                <TraceItem key={item.id} item={item} />
              ))}
            </div>
          )}
        </div>
      ) : (
        <div className="panel-scroll reports-view">
          <div className="reports-toolbar">
            <span>Saved Markdown Reports</span>
            <button
              type="button"
              className="icon-btn"
              onClick={onRefreshReports}
              disabled={loadingReports}
              title="Refresh reports"
            >
              <RefreshCw size={14} className={loadingReports ? "spin" : ""} />
            </button>
          </div>

          {reports.length === 0 ? (
            <div className="panel-empty">
              <FileText size={24} />
              <p>No exported reports</p>
              <span>Ask the agent to export a Markdown post-mortem to see it listed here.</span>
            </div>
          ) : (
            <>
              <div className="report-list">
                {reports.map((rep) => (
                  <div
                    key={rep.filename}
                    className={`report-row ${selectedReport === rep.filename ? "active" : ""}`}
                  >
                    <button
                      type="button"
                      className="report-select"
                      onClick={() => onSelectReport(rep.filename)}
                    >
                      <FileText size={14} />
                      <div className="report-meta">
                        <span className="report-name">{rep.filename}</span>
                        <span className="report-size">
                          {(rep.size_bytes / 1024).toFixed(1)} KB
                        </span>
                      </div>
                    </button>
                    <button
                      type="button"
                      className="icon-btn"
                      onClick={() => onDownloadReport(rep.filename)}
                      title="Download Markdown"
                    >
                      <Download size={14} />
                    </button>
                  </div>
                ))}
              </div>

              {selectedReport && reportContent && (
                <div className="report-preview-box">
                  <div className="report-preview-head">
                    <code>{selectedReport}</code>
                    <button
                      type="button"
                      className="small-btn"
                      onClick={() => onDownloadReport(selectedReport)}
                    >
                      <Download size={12} /> Download
                    </button>
                  </div>
                  <pre className="report-raw">{reportContent}</pre>
                </div>
              )}
            </>
          )}
        </div>
      )}
    </aside>
  );
}