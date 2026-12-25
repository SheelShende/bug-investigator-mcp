import { useEffect, useRef, useState } from "react";
import {
  Search,
  Layers,
  Zap,
  RotateCcw,
  FileText,
  ArrowRight,
  Plus,
} from "lucide-react";

export default function CommandPalette({
  open,
  onClose,
  projects = [],
  activeProject = "",
  scenarios = [],
  reports = [],
  onSelectProject,
  onRunScenario,
  onResetSession,
  onOpenReport,
  onOpenConnect,
}) {
  const [query, setQuery] = useState("");
  const inputRef = useRef(null);

  useEffect(() => {
    if (open) {
      setQuery("");
      setTimeout(() => inputRef.current?.focus(), 10);
    }
  }, [open]);

  if (!open) return null;

  const q = query.trim().toLowerCase();

  const actions = [
    ...(onOpenConnect
      ? [
          {
            id: "connect-project",
            group: "Projects",
            label: "Connect a new project...",
            hint: "GitHub · Logs · DB",
            icon: Plus,
            run: onOpenConnect,
          },
        ]
      : []),
    ...projects.map((p) => ({
      id: `proj-${p.name}`,
      group: "Switch Project",
      label: `${p.name} (${p.log_provider || "logs"} · ${p.db_type || "db"})`,
      hint: p.name === activeProject ? "Active" : p.github_repo || "",
      icon: Layers,
      run: () => onSelectProject(p.name),
    })),
    ...scenarios.map((s) => ({
      id: `scen-${s.id}`,
      group: "Run Incident Scenario",
      label: s.title,
      hint: s.severity || "",
      icon: Zap,
      run: () => onRunScenario(s.prompt),
    })),
    {
      id: "reset-session",
      group: "Session",
      label: "Start a fresh investigation session",
      hint: "Clear chat & trace",
      icon: RotateCcw,
      run: onResetSession,
    },
    ...reports.slice(0, 5).map((r) => ({
      id: `rep-${r.filename}`,
      group: "Saved Reports",
      label: r.filename,
      hint:
        typeof r.size_bytes === "number"
          ? `${(r.size_bytes / 1024).toFixed(1)} KB`
          : "",
      icon: FileText,
      run: () => onOpenReport(r.filename),
    })),
  ].filter(
    (item) =>
      !q ||
      (item.label || "").toLowerCase().includes(q) ||
      (item.group || "").toLowerCase().includes(q) ||
      (item.hint || "").toLowerCase().includes(q)
  );

  return (
    <div className="modal-backdrop palette-backdrop" onClick={onClose}>
      <div className="palette-card" onClick={(e) => e.stopPropagation()}>
        <div className="palette-input-row">
          <Search size={15} />
          <input
            ref={inputRef}
            type="text"
            value={query}
            onChange={(e) => setQuery(e.target.value)}
            placeholder="Switch project, trigger an incident scenario, or open a report..."
          />
          <kbd>ESC</kbd>
        </div>
        <div className="palette-list">
          {actions.length === 0 ? (
            <div className="palette-empty">No matching commands.</div>
          ) : (
            actions.map((item) => {
              const Icon = item.icon;
              return (
                <button
                  key={item.id}
                  type="button"
                  className="palette-item"
                  onClick={() => {
                    onClose();
                    item.run();
                  }}
                >
                  <div className="palette-item-left">
                    {Icon && <Icon size={14} />}
                    <div>
                      <span className="palette-label">{item.label}</span>
                      <span className="palette-group">{item.group}</span>
                    </div>
                  </div>
                  <div className="palette-item-right">
                    <span className="palette-hint">{item.hint}</span>
                    <ArrowRight size={12} />
                  </div>
                </button>
              );
            })
          )}
        </div>
      </div>
    </div>
  );
}