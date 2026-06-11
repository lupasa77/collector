import { formatDateTime, formatStatusLabel, toneFromStatus } from "../lib/dashboard";

export function StatusPill({ label, tone = "neutral" }) {
  return <span className={`status-pill status-${tone}`}>{label}</span>;
}

export function TonePill({ value, tone }) {
  return <StatusPill label={value} tone={tone} />;
}

export function SectionCard({ eyebrow, title, description, children, actions, padded = true, className = "" }) {
  return (
    <section className={`section-card ${className}`.trim()}>
      <div className="section-head">
        <div className="section-title-group">
          {eyebrow ? <p className="section-eyebrow">{eyebrow}</p> : null}
          <h2>{title}</h2>
          {description ? <p>{description}</p> : null}
        </div>
        {actions ? <div className="section-actions">{actions}</div> : null}
      </div>
      <div className={padded ? "section-body" : "section-body section-body-flush"}>{children}</div>
    </section>
  );
}

export function MetricTile({ label, value, note, tone = "neutral" }) {
  return (
    <article className={`metric-tile metric-${tone}`}>
      <p className="metric-label">{label}</p>
      <p className="metric-value">{value}</p>
      {note ? <p className="metric-note">{note}</p> : null}
    </article>
  );
}

export function FactTile({ label, value, note, tone = "neutral" }) {
  return (
    <article className={`fact-tile fact-${tone}`}>
      <p className="fact-label">{label}</p>
      <p className="fact-value">{value}</p>
      {note ? <p className="fact-note">{note}</p> : null}
    </article>
  );
}

export function MiniStat({ label, value }) {
  return (
    <div className="mini-stat">
      <span>{label}</span>
      <strong>{value}</strong>
    </div>
  );
}

export function ModeToggleBasicAdvancedExpert({ value, options, onChange }) {
  return (
    <div className="mode-toggle" role="tablist" aria-label="Page mode">
      {options.map((option) => (
        <button
          key={option.value}
          type="button"
          className={`mode-toggle-btn ${value === option.value ? "active" : ""}`.trim()}
          onClick={() => onChange(option.value)}
        >
          {option.label}
        </button>
      ))}
    </div>
  );
}

export function SegmentedControl({ value, options, onChange, compact = false }) {
  return (
    <div className={`segmented-control ${compact ? "segmented-control-compact" : ""}`.trim()}>
      {options.map((option) => (
        <button
          key={option.value}
          type="button"
          className={`segmented-btn ${value === option.value ? "active" : ""}`.trim()}
          onClick={() => onChange(option.value)}
        >
          {option.label}
        </button>
      ))}
    </div>
  );
}

export function EmptyState({ title, description, action }) {
  return (
    <div className="empty-state">
      <p className="empty-title">{title}</p>
      <p className="empty-description">{description}</p>
      {action}
    </div>
  );
}

export function InlineCode({ children }) {
  return <span className="inline-code">{children}</span>;
}

export function LegendPill({ label, color }) {
  return (
    <span className="legend-pill">
      <span className="legend-dot" style={{ background: color }} />
      {label}
    </span>
  );
}

export function ProgressPill({ label, current, total }) {
  const ratio = total ? Math.max(0, Math.min(current / total, 1)) : 0;
  return (
    <div className="progress-pill">
      <div className="progress-pill-copy">
        <span>{label}</span>
        <strong>
          {current} / {total}
        </strong>
      </div>
      <div className="progress-pill-track">
        <div className="progress-pill-fill" style={{ width: `${ratio * 100}%` }} />
      </div>
    </div>
  );
}

export function EntityStrip({ items }) {
  return (
    <section className="entity-strip">
      {items.map((item) => (
        <article key={item.label} className="entity-card">
          <p className="entity-label">{item.label}</p>
          <p className="entity-value">{item.value}</p>
          {item.note ? <p className="entity-note">{item.note}</p> : null}
        </article>
      ))}
    </section>
  );
}

export function DataTable({ columns, rows, emptyText = "No data yet.", sticky = true, compact = false, rowClassName }) {
  if (!rows || rows.length === 0) {
    return <p className="empty-table">{emptyText}</p>;
  }

  return (
    <div className={`table-wrap ${compact ? "table-wrap-compact" : ""}`.trim()}>
      <table className={`data-table ${sticky ? "sticky-head" : ""}`.trim()}>
        <thead>
          <tr>
            {columns.map((column) => (
              <th key={column.key}>{column.label}</th>
            ))}
          </tr>
        </thead>
        <tbody>
          {rows.map((row, index) => (
            <tr key={row.id ?? row.key ?? `${index}-${row.time_slot ?? "row"}`} className={rowClassName ? rowClassName(row) : ""}>
              {columns.map((column) => (
                <td key={column.key}>{column.render ? column.render(row[column.key], row) : row[column.key] ?? "--"}</td>
              ))}
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

export function Drawer({ isOpen, title, subtitle, onClose, children, actions }) {
  return (
    <div className={`drawer-shell ${isOpen ? "open" : ""}`.trim()} aria-hidden={!isOpen}>
      <button type="button" className={`drawer-backdrop ${isOpen ? "open" : ""}`.trim()} onClick={onClose} aria-label="Close drawer" />
      <aside className={`drawer-panel ${isOpen ? "open" : ""}`.trim()}>
        <div className="drawer-head">
          <div>
            <p className="drawer-eyebrow">Prediction Inspector</p>
            <h3>{title}</h3>
            {subtitle ? <p>{subtitle}</p> : null}
          </div>
          <div className="drawer-head-actions">
            {actions}
            <button type="button" className="ghost-btn" onClick={onClose}>
              Close
            </button>
          </div>
        </div>
        <div className="drawer-body">{children}</div>
      </aside>
    </div>
  );
}

export function Modal({ isOpen, title, subtitle, onClose, children, footer }) {
  if (!isOpen) {
    return null;
  }
  return (
    <div className="modal-shell" role="dialog" aria-modal="true">
      <button type="button" className="modal-backdrop" onClick={onClose} aria-label="Close modal" />
      <div className="modal-panel">
        <div className="modal-head">
          <div>
            <p className="modal-eyebrow">Workflow</p>
            <h3>{title}</h3>
            {subtitle ? <p>{subtitle}</p> : null}
          </div>
          <button type="button" className="ghost-btn" onClick={onClose}>
            Close
          </button>
        </div>
        <div className="modal-body">{children}</div>
        {footer ? <div className="modal-footer">{footer}</div> : null}
      </div>
    </div>
  );
}

export function ContextMenu({ isOpen, title, subtitle, actions, onClose }) {
  if (!isOpen) {
    return null;
  }
  return (
    <div className="context-menu">
      <div className="context-menu-head">
        <div>
          <p className="context-menu-title">{title}</p>
          {subtitle ? <p className="context-menu-subtitle">{subtitle}</p> : null}
        </div>
        <button type="button" className="ghost-btn ghost-btn-small" onClick={onClose}>
          Hide
        </button>
      </div>
      <div className="context-menu-actions">
        {actions.map((action) => (
          <button key={action.label} type="button" className="context-action-btn" onClick={action.onClick}>
            {action.label}
          </button>
        ))}
      </div>
    </div>
  );
}

export function AlertBanner({ alerts }) {
  if (!alerts || alerts.length === 0) {
    return null;
  }

  const latestAlert = alerts[0];
  return (
    <section className="alert-banner">
      <div>
        <p className="alert-banner-title">
          {alerts.length} open critical alert{alerts.length > 1 ? "s" : ""}
        </p>
        <p className="alert-banner-copy">{latestAlert.message}</p>
      </div>
      <div className="alert-banner-side">
        <StatusPill label={formatStatusLabel(latestAlert.status)} tone={toneFromStatus(latestAlert.status)} />
        <span>{formatDateTime(latestAlert.created_at)}</span>
      </div>
    </section>
  );
}

export function KeyValueList({ rows }) {
  return (
    <div className="key-value-list">
      {rows.map((row) => (
        <div key={row.label} className="key-value-row">
          <span>{row.label}</span>
          <strong>{row.value}</strong>
        </div>
      ))}
    </div>
  );
}

export function HeatmapGrid({ columns, rows, getCell, renderLegend }) {
  return (
    <div className="heatmap-shell">
      <div className="heatmap-grid" style={{ gridTemplateColumns: `160px repeat(${columns.length}, minmax(72px, 1fr))` }}>
        <div className="heatmap-corner">as_of / horizon</div>
        {columns.map((column) => (
          <div key={column.key} className="heatmap-column-header">
            {column.label}
          </div>
        ))}
        {rows.map((row) => (
          <FragmentRow key={row.key}>
            <div className="heatmap-row-header">{row.label}</div>
            {columns.map((column) => {
              const cell = getCell(row, column) || {};
              return (
                <div
                  key={`${row.key}-${column.key}`}
                  className={`heatmap-cell ${cell.tone ? `heatmap-${cell.tone}` : ""}`.trim()}
                  style={cell.style}
                  title={cell.title}
                  onClick={cell.onClick}
                  role={cell.onClick ? "button" : undefined}
                  tabIndex={cell.onClick ? 0 : undefined}
                  onKeyDown={
                    cell.onClick
                      ? (event) => {
                          if (event.key === "Enter" || event.key === " ") {
                            event.preventDefault();
                            cell.onClick();
                          }
                        }
                      : undefined
                  }
                >
                  {cell.label ?? ""}
                </div>
              );
            })}
          </FragmentRow>
        ))}
      </div>
      {renderLegend ? <div className="heatmap-legend">{renderLegend()}</div> : null}
    </div>
  );
}

function FragmentRow({ children }) {
  return <>{children}</>;
}
