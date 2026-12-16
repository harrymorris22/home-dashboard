/**
 * HeatingScheduleForm — edit the heating mode and schedule blocks (v0.22).
 *
 * Each block runs from its start time on its days until the next block
 * starts, and says which thermometer(s) count while it's active. Saved via
 * PUT /api/config (server validates; e.g. two blocks at the same day+time
 * are rejected).
 */
import { useEffect, useState } from "react";

import { api } from "../api/client";
import { useConfig } from "../api/hooks";
import {
  DAY_IDS,
  HEATING_SOURCE_LABEL,
  HEATING_SOURCES,
  type DayId,
  type HeatingBlock,
  type HeatingConfig,
  type HeatingMode,
  type HeatingSource,
} from "../api/types";
import { Card } from "../_shared/Card";

type ConfigShape = { heating?: HeatingConfig; [k: string]: unknown };

const DAY_SHORT: Record<DayId, string> = {
  mon: "M",
  tue: "T",
  wed: "W",
  thu: "T",
  fri: "F",
  sat: "S",
  sun: "S",
};

const MODES: { id: HeatingMode; label: string; help: string }[] = [
  { id: "off", label: "Off", help: "Do nothing." },
  { id: "advise", label: "Advise", help: "Show decisions; never touch the iT500." },
  { id: "control", label: "Control", help: "Set the iT500's target from the schedule." },
];

const INPUT = "bg-surface text-primary border border-secondary/40 rounded px-2 py-1";

const NEW_BLOCK: HeatingBlock = {
  label: "",
  days: [...DAY_IDS],
  start_local: "07:00",
  target_c: 20,
  sensors: ["downstairs"],
  combine: "average",
  fallback: "thermostat",
};

function sortBlocks(blocks: HeatingBlock[]): HeatingBlock[] {
  return [...blocks].sort((a, b) => a.start_local.localeCompare(b.start_local));
}

function toggle<T>(list: T[], item: T, ordered: readonly T[]): T[] {
  const next = list.includes(item) ? list.filter((x) => x !== item) : [...list, item];
  return ordered.filter((x) => next.includes(x));
}

export function HeatingScheduleForm() {
  const { data, mutate } = useConfig();
  const [draft, setDraft] = useState<ConfigShape | null>(null);
  const [saving, setSaving] = useState(false);
  const [feedback, setFeedback] = useState<{ kind: "ok" | "err"; msg: string } | null>(null);

  useEffect(() => {
    if (data) setDraft(JSON.parse(JSON.stringify(data)) as ConfigShape);
  }, [data]);

  const heating = draft?.heating;
  if (!draft || !heating) {
    return (
      <Card>
        <p className="text-secondary text-sm">Loading heating schedule…</p>
      </Card>
    );
  }

  const setHeating = (patch: Partial<HeatingConfig>) =>
    setDraft((prev) => (prev && prev.heating ? { ...prev, heating: { ...prev.heating, ...patch } } : prev));

  const setBlock = (i: number, patch: Partial<HeatingBlock>) =>
    setHeating({ blocks: heating.blocks.map((b, j) => (j === i ? { ...b, ...patch } : b)) });

  const save = async () => {
    setFeedback(null);
    setSaving(true);
    try {
      const payload = { ...draft, heating: { ...heating, blocks: sortBlocks(heating.blocks) } };
      await api.put("/api/config", payload);
      await mutate();
      setFeedback({ kind: "ok", msg: "Saved." });
    } catch (e: unknown) {
      const detail = (e as { detail?: { detail?: unknown } })?.detail?.detail;
      let msg = "Save failed.";
      if (Array.isArray(detail) && detail.length > 0) {
        const first = detail[0] as { loc?: (string | number)[]; msg?: string };
        msg = `${first.loc?.join(".") ?? ""}: ${first.msg ?? "invalid"}`;
      }
      setFeedback({ kind: "err", msg });
    } finally {
      setSaving(false);
    }
  };

  const reset = () => {
    if (data) setDraft(JSON.parse(JSON.stringify(data)) as ConfigShape);
    setFeedback(null);
  };

  return (
    <Card>
      <h2 className="hud-label mb-3">Heating schedule</h2>
      <p className="text-xs text-secondary mb-4">
        Each block starts at its time on the ticked days and runs until the next block starts
        (including across midnight). The chosen thermometers decide when the iT500 is told to heat.
        If they all go stale, the fallback is used; if that's stale too, the iT500 is set to the
        target and regulates on its own sensor.
      </p>

      <fieldset className="border border-secondary/30 rounded p-4 mb-4">
        <legend className="hud-label px-1">Mode</legend>
        <div className="flex flex-wrap gap-2">
          {MODES.map((m) => (
            <label
              key={m.id}
              className={`flex-1 min-w-[140px] border rounded p-2 cursor-pointer text-sm ${
                heating.mode === m.id ? "border-primary border-2" : "border-secondary/40"
              }`}
            >
              <input
                type="radio"
                name="heating-mode"
                className="sr-only"
                checked={heating.mode === m.id}
                onChange={() => setHeating({ mode: m.id })}
              />
              <span className="font-bold uppercase tracking-label text-xs text-primary">{m.label}</span>
              <span className="block text-xs text-secondary">{m.help}</span>
            </label>
          ))}
        </div>
      </fieldset>

      <div className="space-y-3">
        {heating.blocks.length === 0 && (
          <p className="text-sm text-secondary">No blocks — heating stays idle.</p>
        )}
        {heating.blocks.map((b, i) => (
          <fieldset key={i} className="border border-secondary/30 rounded p-4 space-y-3">
            <legend className="hud-label px-1">{b.label || `Block ${i + 1}`}</legend>

            <div className="flex flex-wrap items-center gap-3 text-sm">
              <input
                type="text"
                placeholder="Label (e.g. Night)"
                value={b.label}
                onChange={(e) => setBlock(i, { label: e.target.value })}
                className={`${INPUT} flex-1 min-w-[120px]`}
              />
              <label className="flex items-center gap-1">
                <span className="text-secondary">From</span>
                <input
                  type="time"
                  value={b.start_local}
                  onChange={(e) => setBlock(i, { start_local: e.target.value })}
                  className={INPUT}
                />
              </label>
              <label className="flex items-center gap-1">
                <span className="text-secondary">Target</span>
                <input
                  type="number"
                  min={5}
                  max={30}
                  step={0.5}
                  value={b.target_c}
                  onChange={(e) => setBlock(i, { target_c: parseFloat(e.target.value) })}
                  className={`${INPUT} w-20 text-right tabular-nums`}
                />
                <span className="text-secondary">°C</span>
              </label>
            </div>

            <div className="flex flex-wrap gap-1" role="group" aria-label="Days">
              {DAY_IDS.map((d) => {
                const on = b.days.includes(d);
                return (
                  <button
                    key={d}
                    type="button"
                    title={d}
                    aria-pressed={on}
                    onClick={() => setBlock(i, { days: toggle(b.days, d, DAY_IDS) })}
                    className={`w-9 h-9 rounded text-xs font-bold uppercase ${
                      on ? "bg-primary text-surface" : "border border-secondary/40 text-secondary"
                    }`}
                  >
                    {DAY_SHORT[d]}
                  </button>
                );
              })}
            </div>

            <div className="text-sm">
              <span className="text-secondary mr-2">Thermometers</span>
              <div className="inline-flex flex-wrap gap-x-3 gap-y-1">
                {HEATING_SOURCES.map((s) => (
                  <label key={s} className="flex items-center gap-1">
                    <input
                      type="checkbox"
                      checked={b.sensors.includes(s)}
                      onChange={() =>
                        setBlock(i, { sensors: toggle<HeatingSource>(b.sensors, s, HEATING_SOURCES) })
                      }
                    />
                    {HEATING_SOURCE_LABEL[s]}
                  </label>
                ))}
              </div>
            </div>

            <div className="flex flex-wrap items-center gap-3 text-sm">
              {b.sensors.length > 1 && (
                <label className="flex items-center gap-1">
                  <span className="text-secondary">Use</span>
                  <select
                    value={b.combine}
                    onChange={(e) => setBlock(i, { combine: e.target.value as HeatingBlock["combine"] })}
                    className={INPUT}
                  >
                    <option value="average">Average</option>
                    <option value="coldest">Coldest</option>
                  </select>
                </label>
              )}
              <label className="flex items-center gap-1">
                <span className="text-secondary">Fallback</span>
                <select
                  value={b.fallback ?? ""}
                  onChange={(e) =>
                    setBlock(i, { fallback: (e.target.value || null) as HeatingSource | null })
                  }
                  className={INPUT}
                >
                  <option value="">None</option>
                  {HEATING_SOURCES.filter((s) => !b.sensors.includes(s)).map((s) => (
                    <option key={s} value={s}>
                      {HEATING_SOURCE_LABEL[s]}
                    </option>
                  ))}
                </select>
              </label>
              <button
                type="button"
                onClick={() => setHeating({ blocks: heating.blocks.filter((_, j) => j !== i) })}
                className="ml-auto text-xs uppercase tracking-label font-bold text-secondary hover:text-primary"
              >
                Remove
              </button>
            </div>
          </fieldset>
        ))}
      </div>

      <div className="flex flex-wrap items-center gap-3 mt-4">
        <button
          type="button"
          onClick={() => setHeating({ blocks: [...heating.blocks, { ...NEW_BLOCK, days: [...DAY_IDS] }] })}
          className="hud-button-secondary"
        >
          Add block
        </button>
        <button type="button" onClick={save} disabled={saving} className="hud-button-primary disabled:opacity-50">
          {saving ? "Saving…" : "Save heating"}
        </button>
        <button type="button" onClick={reset} className="hud-button-secondary">
          Reset
        </button>
        {feedback && (
          <span
            className={`text-sm uppercase tracking-label font-bold ${
              feedback.kind === "ok" ? "text-primary" : "text-tertiary"
            }`}
          >
            {feedback.msg}
          </span>
        )}
      </div>
    </Card>
  );
}
