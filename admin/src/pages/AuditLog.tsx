import { useState } from "react";
import { useAuditLogs } from "../api/hooks";
import { ActivityTable } from "../components/Activity";
import { Button, Card, ErrorBox, PageHeader } from "../components/ui";
import { useAuth } from "../lib/auth";

export default function AuditLog() {
  const { orgId } = useAuth();
  const [page, setPage] = useState(1);
  const logs = useAuditLogs(orgId, page);
  if (!orgId) return <p className="text-sm text-slate-500">Select an organization first.</p>;
  const pages = logs.data ? Math.max(1, Math.ceil(logs.data.total / logs.data.size)) : 1;

  return (
    <div className="space-y-5">
      <PageHeader title="Audit log" subtitle="Every change in this organization: who did it, what changed and when. Click a row for the full record." />
      <Card
        title={`${logs.data?.total ?? 0} entries`}
        actions={
          <>
            <Button variant="secondary" disabled={page <= 1} onClick={() => setPage(page - 1)}>
              Prev
            </Button>
            <span className="self-center text-xs text-slate-500">
              {page} / {pages}
            </span>
            <Button variant="secondary" disabled={page >= pages} onClick={() => setPage(page + 1)}>
              Next
            </Button>
          </>
        }
      >
        <ErrorBox error={logs.error} />
        <ActivityTable rows={logs.data?.items ?? []} showOrg={false} />
      </Card>
    </div>
  );
}
