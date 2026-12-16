/**
 * HeatingPanel — live view of the schedule-driven iT500 controller (v0.22).
 *
 * Shows which schedule block is active, which thermometer(s) it's reading,
 * whether it's calling for heat, what the iT500 itself says, and boost
 * controls. In advise mode it says what it *would* set the iT500 to.
 */
import { useState } from "react";

import { api } from "../api/client";
import { useHeating } from "../api/hooks";
import { HEATING_SOURCE_LABEL, type HeatingStatus } from "../api/types";
import { Card } from "../_shared/Card";
import { formatTime, relativeTime } from "../_shared/time";

const MODE_LABEL: Record<HeatingStatus["mode"], string> = {
  off: "Off",
  advise: "Advise only",
  control: "Controlling iT500",
};

function fmt(c: number | null | undefined): string {
  return c === null || c === undefined ? "—" : `${c.toFixed(1)}°C`;
}

function headline(h: HeatingStatus): string {
  if (h.mode === "off") return "Heating control off";
  if (h.failsafe) return "Fail-safe: iT500 on its own sensor";
  return h.heat_on ? "Heating on" : "Heating idle";
}

export function HeatingPanel() {
  const { data: h, error, mutate } = useHeating();
  const [busy, setBusy] = useState(false);
  const [boostTarget, setBoostTarget] = useState(21);
  const [boostHours, setBoostHours] = useState(1);
  const [feedback, setFeedback] = useState<string | null>(null);

  if (error) {
    return (
      <Card>
        <h2 className="hud-label mb-2">Heating</h2>
        <p className="text-sm text-secondary">Could not load /api/heating.</p>
      </Card>
    );
  }
  if (!h) return null;

  const call = async (fn: () => Promise<HeatingStatus>) => {
    setBusy(true);
    setFeedback(null);
    try {
      await mutate(await fn(), { revalidate: false });
    } catch {
      setFeedback("Request failed.");
    } finally {
      setBusy(false);
    }
  };

  const boost = () =>
    call(() =>
      api.post<HeatingStatus>("/api/heating/override", {
        target_c: boostTarget,
        hours: boostHours,
      }),
    );
  const cancel = () => call(() => api.del<HeatingStatus>("/api/heating/override"));

  const sources = h.sources_used.map((s) => HEATING_SOURCE_LABEL[s]).join(" + ");
  const t = h.thermostat;

  return (
    <Card>
      <div className="flex flex-wrap items-baseline justify-between gap-2 mb-3">
        <h2 className="hud-label">Heating</h2>
        <span className="hud-label border border-secondary/40 rounded px-2 py-0.5">
          {MODE_LABEL[h.mode]}
        </span>
      </div>

      <p className="font-display uppercase text-2xl text-primary leading-tight">{headline(h)}</p>
      <p className="text-sm text-primary mt-1 tabular-nums">
        {h.measured_c !== null && (
          <>
            {sources} {fmt(h.measured_c)} → target {fmt(h.target_c)}
          </>
        )}
        {h.measured_c === null && h.target_c !== null && <>Target {fmt(h.target_c)}</>}
      </p>

      <dl className="grid grid-cols-[auto_1fr] gap-x-4 gap-y-1 text-sm mt-3">
        <dt className="text-secondary">Schedule</dt>
        <dd className="text-primary">
          {h.override
            ? `Boost to ${fmt(h.override.target_c)} until ${formatTime(h.override.expires_at)}`
            : (h.block?.label ?? "No blocks")}
        </dd>
        {h.block && (
          <>
            <dt className="text-secondary">Primary</dt>
            <dd className="text-primary">
              {h.block.sensors.map((s) => HEATING_SOURCE_LABEL[s]).join(", ")}
              {h.used_fallback && <span className="font-bold"> · stale, using fallback {sources}</span>}
            </dd>
          </>
        )}
        {h.next_change && (
          <>
            <dt className="text-secondary">Next</dt>
            <dd className="text-primary">
              {formatTime(h.next_change.at)} {h.next_change.label} · {fmt(h.next_change.target_c)}
            </dd>
          </>
        )}
        <dt className="text-secondary">iT500</dt>
        <dd className="text-primary tabular-nums">
          {!t.configured
            ? "Entity not configured (add-on option ha_heating_entity)"
            : !t.available
              ? "Unavailable"
              : `Reads ${fmt(t.current_c)} · set to ${fmt(t.setpoint_c)}`}
        </dd>
        {h.mode !== "off" && (
          <>
            <dt className="text-secondary">{h.mode === "advise" ? "Would set" : "Wants"}</dt>
            <dd className="text-primary tabular-nums">
              iT500 → {fmt(h.desired_setpoint_c)}
              {h.mode === "control" && h.last_write_at && (
                <span className="text-secondary"> · last write {relativeTime(h.last_write_at)}</span>
              )}
            </dd>
          </>
        )}
      </dl>

      {h.last_error && (
        <p className="text-sm text-primary font-bold mt-2">Last write failed: {h.last_error}</p>
      )}

      <ul className="text-xs text-secondary mt-3 space-y-0.5">
        {h.reasons.map((r) => (
          <li key={r}>{r}</li>
        ))}
      </ul>

      <div className="flex flex-wrap items-center gap-2 mt-4">
        <label className="flex items-center gap-1 text-sm">
          <span className="text-secondary">Boost to</span>
          <input
            type="number"
            min={5}
            max={30}
            step={0.5}
            value={boostTarget}
            onChange={(e) => setBoostTarget(parseFloat(e.target.value))}
            className="bg-surface text-primary border border-secondary/40 rounded px-2 py-1 w-20 text-right tabular-nums"
          />
          <span className="text-secondary">°C for</span>
          <select
            value={boostHours}
            onChange={(e) => setBoostHours(parseFloat(e.target.value))}
            className="bg-surface text-primary border border-secondary/40 rounded px-2 py-1"
          >
            {[0.5, 1, 2, 3, 4, 6].map((n) => (
              <option key={n} value={n}>
                {n < 1 ? "30 min" : `${n} h`}
              </option>
            ))}
          </select>
        </label>
        <button type="button" onClick={boost} disabled={busy} className="hud-button-secondary disabled:opacity-50">
          Boost
        </button>
        {h.override && (
          <button type="button" onClick={cancel} disabled={busy} className="hud-button-secondary disabled:opacity-50">
            Cancel boost
          </button>
        )}
        {feedback && <span className="text-sm text-primary font-bold">{feedback}</span>}
      </div>
    </Card>
  );
}
