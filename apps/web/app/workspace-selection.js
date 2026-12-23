"use client";

import { useEffect, useState } from "react";

export function useWorkspace({api, selected, choose}) {
  const [spaces, setSpaces] = useState(null);
  const [failed, setFailed] = useState(false);
  useEffect(() => {
    let active = true;
    api("/workspaces").then(rows => {
      if (!active) return;
      setSpaces(rows);
      if (rows.length) choose(previous => previous || rows[0].workspace_id);
    }).catch(() => { if (active) setFailed(true); });
    return () => { active = false; };
  }, [api, choose]);
  const id = spaces?.some(row => row.workspace_id === selected) ? selected : "";
  return {spaces, failed, id};
}

export function WorkspacePicker({label, spaces, id, choose}) {
  return <>
    {!id && <p role="alert">Previous workspace unavailable. Choose a workspace to continue.</p>}
    <label>{label}<select value={id} onChange={event => choose(event.target.value)}>
      {!id && <option disabled value="">Choose workspace</option>}
      {spaces.map(row => <option key={row.workspace_id} value={row.workspace_id}>{row.name} ({row.slug})</option>)}
    </select></label>
  </>;
}
