import type { AuditEntryDTO } from "../../api/types";
import { formatCairoDateTime, shortId } from "../../lib/format";
import { useLocalizedText } from "../overview/useLocalizedText";

export interface AuditTableProps {
  entries: readonly AuditEntryDTO[];
}

export function AuditTable({ entries }: AuditTableProps) {
  const t = useLocalizedText();

  return (
    <div className="table-wrap">
      <table className="data-table" data-testid="audit-table">
        <thead>
          <tr>
            <th>{t("audit.table.time")}</th>
            <th>{t("audit.table.actor")}</th>
            <th>{t("audit.table.role")}</th>
            <th>{t("audit.table.action")}</th>
            <th>{t("audit.table.resource")}</th>
            <th>{t("audit.table.correlation")}</th>
          </tr>
        </thead>
        <tbody>
          {entries.map((entry) => (
            <tr key={entry.id}>
              <td className="nowrap">{formatCairoDateTime(entry.occurred_at)}</td>
              <td className="mono">{entry.actor_id}</td>
              <td>
                <span className="badge badge--neutral">{entry.actor_role}</span>
              </td>
              <td className="mono">{entry.action}</td>
              <td className="mono">
                {entry.resource_type}:{shortId(entry.resource_id, 8)}
              </td>
              <td className="mono">{shortId(entry.correlation_id, 8)}</td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}
