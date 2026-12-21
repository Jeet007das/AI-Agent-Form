// Form A: tender overview. An ordinary React Hook Form app; the assistant is mounted on it, not built into it.
import { useEffect, useRef, useState } from "react";
import { Controller, useForm, useWatch } from "react-hook-form";
import { mountAssistant } from "@form-assistant/ui";
import { lookup, submitForm, type LookupItem } from "./api";
import { Combobox } from "./Combobox";

const RELEASE = import.meta.env.VITE_RELEASE === "B" ? "B" : "A";

type Values = {
  tender_reference: string;
  project_title: string;
  project_description: string;
  bidder_organization: string;
  procurement_mode: string;
  work_category: string;
  state: string;
  district: string;
  office: string;
  deadline: string;
  delivery_days: string;
  estimated_budget: string;
  joint_venture: string;
  partner_organization: string;
  partner_share: string;
  notes: string;
  funding_source: string;
};

const EMPTY: Values = {
  tender_reference: "",
  project_title: "",
  project_description: "",
  bidder_organization: "",
  procurement_mode: "",
  work_category: "",
  state: "",
  district: "",
  office: "",
  deadline: "",
  delivery_days: "",
  estimated_budget: "",
  joint_venture: "",
  partner_organization: "",
  partner_share: "",
  notes: "",
  funding_source: "",
};

function useChildOptions(kind: string, parent: string) {
  // Options are stored with the parent they belong to, so results for an old parent can never show.
  const [loaded, setLoaded] = useState<{ key: string; items: LookupItem[] } | null>(null);
  const key = `${kind}:${parent}`;
  const wanted = Boolean(parent) || kind === "states";
  useEffect(() => {
    if (!wanted) return;
    const controller = new AbortController();
    lookup(kind, parent ? { parent } : {}, controller.signal)
      .then((items) => setLoaded({ key, items }))
      .catch(() => {
        if (!controller.signal.aborted) setLoaded({ key, items: [] });
      });
    return () => controller.abort();
  }, [kind, parent, key, wanted]);
  const ready = loaded?.key === key;
  return { items: ready ? loaded.items : [], busy: wanted && !ready };
}

// How each control gets its data: shown as a small tag next to the label (decoration of this host app only).
const KIND: Record<string, string> = {
  tender_reference: "search",
  bidder_organization: "search",
  partner_organization: "conditional",
  partner_share: "conditional",
  procurement_mode: "static",
  work_category: "static",
  funding_source: "static",
  state: "dynamic",
  district: "dependent",
  office: "dependent",
  currency: "computed",
};

const SUGGESTIONS = [
  "Open tender, civil works, in West Bengal, North 24 Parganas. Delivery in 30 days.",
  "Bidder is Orion Engineering, no joint venture.",
  "Project title is River Pump Upgrade, deadline 15 January 2027.",
];

function Field({
  id,
  label,
  required,
  error,
  hint,
  children,
  wide,
}: {
  id: string;
  label: string;
  required?: boolean;
  error?: string;
  hint?: string;
  children: React.ReactNode;
  wide?: boolean;
}) {
  return (
    <div className={`field${wide ? " span-2" : ""}`} data-kind={KIND[id]}>
      <label htmlFor={id}>
        {label}
        {required && (
          <span className="req" aria-hidden="true">
            *
          </span>
        )}
      </label>
      {children}
      {hint && !error && (
        <span className="hint" id={`${id}-hint`}>
          {hint}
        </span>
      )}
      {error && (
        <span className="error" id={`${id}-error`}>
          {error}
        </span>
      )}
    </div>
  );
}

export function App() {
  const { register, control, handleSubmit, setValue, reset, setError, formState } = useForm<Values>({
    defaultValues: EMPTY,
  });
  const [outcome, setOutcome] = useState<{ ok: boolean; text: string } | null>(null);
  const formRef = useRef<HTMLFormElement>(null);
  const dockRef = useRef<HTMLElement>(null);
  const state = useWatch({ control, name: "state" });
  const district = useWatch({ control, name: "district" });
  const jv = useWatch({ control, name: "joint_venture" });
  const states = useChildOptions("states", "");
  const districts = useChildOptions("districts", state);
  const offices = useChildOptions("offices", district);
  const errors = formState.errors;

  // Plug-and-play: one call on an explicitly chosen form root.
  useEffect(() => {
    const assistant = mountAssistant({
      root: formRef.current!,
      apiBase: "/assistant-api/v1",
      heading: "Tender assistant",
      container: dockRef.current!, // docked beside the form, never over it
      suggestions: SUGGESTIONS,
    });
    return () => assistant.destroy();
  }, []);

  const onSubmit = handleSubmit(async (values) => {
    // Each release submits only the fields it renders.
    const omit = RELEASE === "B" ? ["project_title", "notes"] : ["project_description", "funding_source"];
    if (values.joint_venture !== "yes") omit.push("partner_organization", "partner_share");
    const payload: Record<string, unknown> = Object.fromEntries(
      Object.entries(values).filter(([key]) => !omit.includes(key)),
    );
    const result = await submitForm("tender-overview", RELEASE, payload);
    if (result.ok) {
      setOutcome({ ok: true, text: result.reference! });
      reset(EMPTY);
    } else {
      setOutcome({ ok: false, text: result.message ?? "Submission failed." });
      Object.entries(result.fields ?? {}).forEach(([name, message]) => setError(name as keyof Values, { message }));
    }
  });

  const err = (name: keyof Values) => errors[name]?.message as string | undefined;
  const titleKey = RELEASE === "B" ? "project_description" : "project_title";

  return (
    <>
      <header className="appbar">
        <a className="brand" href="/">
          <span className="brand-mark" aria-hidden="true" />
          Tender Desk
        </a>
        <nav className="appnav" aria-label="Forms">
          <a href={RELEASE === "B" ? "/react-b/" : "/react/"} aria-current="page">
            Tender overview
          </a>
          <a href="/angular/">Technical bid</a>
          <a href={RELEASE === "B" ? "/vue-b/" : "/vue/"}>Commercial bid</a>
        </nav>
        <span className="release">Release {RELEASE}</span>
      </header>
      <div className="workspace">
        <main className="page">
          <div className="crumbs">Tenders / New tender</div>
          <h1 className="page-title" id="form-title">
            Tender overview
          </h1>
          <p className="page-lead">
            Register the tender, the bidding organisation and where the work happens. Fields marked * are required.
          </p>
          <div className="legend" aria-hidden="true">
            <span className="tag tag-static">Static list</span>
            <span className="tag tag-dynamic">Dynamic · API</span>
            <span className="tag tag-dependent">Depends on parent</span>
            <span className="tag tag-search">Remote search</span>
            <span className="tag tag-conditional">Conditional</span>
            <span className="tag tag-computed">Read-only</span>
          </div>
          {outcome?.ok && (
            <div className="banner ok" role="status">
              <div>
                <strong>Submitted</strong>Reference <code>{outcome.text}</code>
              </div>
            </div>
          )}
          {outcome && !outcome.ok && (
            <div className="banner bad" role="alert">
              <div>
                <strong>Not submitted</strong>
                {outcome.text}
              </div>
            </div>
          )}
          <form id="tender-form" ref={formRef} aria-labelledby="form-title" onSubmit={onSubmit} noValidate>
            <section className="section" aria-label="Tender">
              <h2>Tender</h2>
              <div className="grid">
                <Field
                  id="tender_reference"
                  label="Tender reference"
                  required
                  error={err("tender_reference")}
                  hint="Search by number or title"
                >
                  <Controller
                    name="tender_reference"
                    control={control}
                    rules={{ required: "Required." }}
                    render={({ field }) => (
                      <Combobox
                        id="tender_reference"
                        kind="tenders"
                        value={field.value}
                        onChange={field.onChange}
                        required
                        invalid={!!err("tender_reference")}
                      />
                    )}
                  />
                </Field>
                <Field
                  id={titleKey}
                  label={RELEASE === "B" ? "Project description" : "Project title"}
                  required
                  error={err(titleKey)}
                >
                  <input
                    id={titleKey}
                    className="input"
                    maxLength={120}
                    required
                    aria-invalid={!!err(titleKey) || undefined}
                    {...register(titleKey, {
                      required: "Required.",
                      maxLength: { value: 120, message: "At most 120 characters." },
                    })}
                  />
                </Field>
                <Field id="procurement_mode" label="Procurement mode" required error={err("procurement_mode")}>
                  <select
                    id="procurement_mode"
                    className="input"
                    required
                    {...register("procurement_mode", { required: "Required." })}
                  >
                    <option value="">Choose…</option>
                    <option value="open">Open</option>
                    <option value="limited">Limited</option>
                    <option value="single_source">Single source</option>
                  </select>
                </Field>
                <Field id="work_category" label="Work category" required error={err("work_category")}>
                  <select
                    id="work_category"
                    className="input"
                    required
                    {...register("work_category", { required: "Required." })}
                  >
                    <option value="">Choose…</option>
                    <option value="civil">Civil</option>
                    <option value="mechanical">Mechanical</option>
                    <option value="electrical">Electrical</option>
                  </select>
                </Field>
                {RELEASE === "B" && (
                  <Field id="funding_source" label="Funding source" required error={err("funding_source")}>
                    <select
                      id="funding_source"
                      className="input"
                      required
                      {...register("funding_source", { required: "Required." })}
                    >
                      <option value="">Choose…</option>
                      <option value="state_budget">State budget</option>
                      <option value="central_grant">Central grant</option>
                      <option value="world_bank">World Bank loan</option>
                    </select>
                  </Field>
                )}
              </div>
            </section>

            <section className="section" aria-label="Bidder">
              <h2>Bidder</h2>
              <div className="grid">
                <Field
                  id="bidder_organization"
                  label="Bidder organization"
                  required
                  error={err("bidder_organization")}
                  hint="Similar names exist; check the city"
                >
                  <Controller
                    name="bidder_organization"
                    control={control}
                    rules={{ required: "Required." }}
                    render={({ field }) => (
                      <Combobox
                        id="bidder_organization"
                        kind="organizations"
                        value={field.value}
                        onChange={field.onChange}
                        required
                        invalid={!!err("bidder_organization")}
                      />
                    )}
                  />
                </Field>
                <fieldset className="choices field" data-kind="static">
                  <legend>
                    Joint venture?
                    <span className="req" aria-hidden="true">
                      *
                    </span>
                  </legend>
                  <label className="pill">
                    <input
                      type="radio"
                      value="yes"
                      required
                      {...register("joint_venture", { required: "Required." })}
                    />{" "}
                    Yes
                  </label>
                  <label className="pill">
                    <input type="radio" value="no" required {...register("joint_venture", { required: "Required." })} />{" "}
                    No
                  </label>
                  {err("joint_venture") && <span className="error">{err("joint_venture")}</span>}
                </fieldset>
                {jv === "yes" && (
                  <>
                    <Field
                      id="partner_organization"
                      label="Partner organization"
                      required
                      error={err("partner_organization")}
                    >
                      <Controller
                        name="partner_organization"
                        control={control}
                        rules={{ required: "Required." }}
                        render={({ field }) => (
                          <Combobox
                            id="partner_organization"
                            kind="organizations"
                            value={field.value}
                            onChange={field.onChange}
                            required
                          />
                        )}
                      />
                    </Field>
                    <Field id="partner_share" label="Partner share (%)" required error={err("partner_share")}>
                      <input
                        id="partner_share"
                        className="input"
                        type="number"
                        min={1}
                        max={99}
                        required
                        {...register("partner_share", { required: "Required." })}
                      />
                    </Field>
                  </>
                )}
              </div>
            </section>

            <section className="section" aria-label="Location">
              <h2>Location</h2>
              <div className="grid">
                <Field id="state" label="State" required error={err("state")}>
                  <select
                    id="state"
                    className="input"
                    required
                    aria-busy={states.busy || undefined}
                    {...register("state", {
                      required: "Required.",
                      onChange: () => {
                        setValue("district", "");
                        setValue("office", "");
                      },
                    })}
                  >
                    <option value="">Choose…</option>
                    {states.items.map((s) => (
                      <option key={s.id} value={s.id}>
                        {s.label}
                      </option>
                    ))}
                  </select>
                </Field>
                <Field id="district" label="District" required error={err("district")}>
                  <select
                    id="district"
                    className="input"
                    required
                    disabled={!state || districts.busy}
                    aria-busy={districts.busy || undefined}
                    {...register("district", { required: "Required.", onChange: () => setValue("office", "") })}
                  >
                    <option value="">{state ? "Choose…" : "Choose a state first"}</option>
                    {districts.items.map((d) => (
                      <option key={d.id} value={d.id}>
                        {d.label}
                      </option>
                    ))}
                  </select>
                </Field>
                <Field id="office" label="Office" required error={err("office")}>
                  <select
                    id="office"
                    className="input"
                    required
                    disabled={!district || offices.busy}
                    aria-busy={offices.busy || undefined}
                    {...register("office", { required: "Required." })}
                  >
                    <option value="">{district ? "Choose…" : "Choose a district first"}</option>
                    {offices.items.map((o) => (
                      <option key={o.id} value={o.id}>
                        {o.label}
                      </option>
                    ))}
                  </select>
                </Field>
              </div>
            </section>

            <section className="section" aria-label="Schedule and budget">
              <h2>Schedule and budget</h2>
              <div className="grid">
                <Field id="deadline" label="Deadline" required error={err("deadline")} hint="Must be in the future">
                  <input
                    id="deadline"
                    className="input"
                    type="date"
                    required
                    {...register("deadline", { required: "Required." })}
                  />
                </Field>
                <Field id="delivery_days" label="Delivery duration (days)" required error={err("delivery_days")}>
                  <input
                    id="delivery_days"
                    className="input"
                    type="number"
                    min={1}
                    max={365}
                    required
                    {...register("delivery_days", {
                      required: "Required.",
                      min: { value: 1, message: "At least 1 day." },
                      max: { value: 365, message: "At most 365 days." },
                    })}
                  />
                </Field>
                <Field id="estimated_budget" label="Estimated budget" error={err("estimated_budget")}>
                  <div className="affix">
                    <input
                      id="estimated_budget"
                      className="input"
                      inputMode="decimal"
                      aria-describedby="currency-unit"
                      {...register("estimated_budget", {
                        pattern: { value: /^\d+(\.\d{1,2})?$/, message: "Use a positive amount, up to 2 decimals." },
                      })}
                    />
                    <span className="unit" id="currency-unit">
                      INR
                    </span>
                  </div>
                </Field>
                <Field id="currency" label="Currency">
                  <input id="currency" className="input" value="INR" readOnly />
                </Field>
                {RELEASE === "A" && (
                  <Field id="notes" label="Notes" error={err("notes")} wide>
                    <textarea
                      id="notes"
                      className="input"
                      maxLength={500}
                      {...register("notes", { maxLength: { value: 500, message: "At most 500 characters." } })}
                    />
                  </Field>
                )}
              </div>
            </section>

            <div className="actionbar">
              <div className="actionbar-inner">
                <span className="status">
                  {formState.isSubmitting ? "Submitting…" : "Review the details, then submit."}
                </span>
                <div style={{ display: "flex", gap: 8 }}>
                  <button
                    type="button"
                    className="btn btn-ghost"
                    onClick={() => {
                      reset(EMPTY);
                      setOutcome(null);
                    }}
                  >
                    Reset
                  </button>
                  <button type="submit" className="btn btn-primary" disabled={formState.isSubmitting}>
                    Submit tender
                  </button>
                </div>
              </div>
            </div>
          </form>
        </main>
        <aside className="dock" ref={dockRef} aria-label="Assistant" />
      </div>
    </>
  );
}
