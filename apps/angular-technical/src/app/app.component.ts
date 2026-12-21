// Form B: technical bid. An ordinary Angular Reactive Forms app; the assistant is mounted on its form root.
import {
  type AfterViewInit,
  ChangeDetectorRef,
  Component,
  type ElementRef,
  inject,
  type OnDestroy,
  signal,
  viewChild,
} from "@angular/core";
import { takeUntilDestroyed } from "@angular/core/rxjs-interop";
import { FormArray, FormControl, FormGroup, ReactiveFormsModule, Validators } from "@angular/forms";
import { mountAssistant, type AssistantHandle } from "@form-assistant/ui";
import { lookup, submitForm, type LookupItem } from "./api";
import { SearchControlComponent } from "./search-control.component";

let rowCounter = 1;
const equipmentRow = () =>
  new FormGroup({
    row_key: new FormControl(`EQ-${rowCounter++}`, { nonNullable: true }),
    item: new FormControl("", { nonNullable: true, validators: Validators.required }),
    model: new FormControl("", { nonNullable: true }),
    quantity: new FormControl("", { nonNullable: true, validators: [Validators.required, Validators.min(1)] }),
    uom: new FormControl("", { nonNullable: true, validators: Validators.required }),
    remarks: new FormControl("", { nonNullable: true, validators: Validators.maxLength(200) }),
  });
const requirementRow = (item: LookupItem) =>
  new FormGroup({
    requirement_id: new FormControl(item.id, { nonNullable: true }),
    statement: new FormControl(item.label, { nonNullable: true }),
    response: new FormControl("", { nonNullable: true }),
    evidence: new FormControl("", { nonNullable: true }),
  });

@Component({
  selector: "app-root",
  standalone: true,
  imports: [ReactiveFormsModule, SearchControlComponent],
  templateUrl: "./app.component.html",
})
export class AppComponent implements AfterViewInit, OnDestroy {
  readonly formEl = viewChild.required<ElementRef<HTMLFormElement>>("formEl");
  readonly equipmentBody = viewChild.required<ElementRef<HTMLElement>>("equipmentBody");
  readonly dock = viewChild.required<ElementRef<HTMLElement>>("dock");
  readonly packages = signal<LookupItem[]>([]);
  readonly models = signal<LookupItem[]>([]);
  readonly standards = signal<LookupItem[]>([]);
  readonly uoms = signal<LookupItem[]>([]);
  readonly documents = signal<LookupItem[]>([]);
  readonly loading = signal({ packages: false, models: false });
  readonly standardsFilter = signal("");
  readonly outcome = signal<{ ok: boolean; text: string } | null>(null);
  readonly serverErrors = signal<Record<string, string>>({});
  readonly submitting = signal(false);
  private assistant: AssistantHandle | null = null;
  private readonly changes = inject(ChangeDetectorRef);

  readonly form = new FormGroup({
    tender: new FormControl("", { nonNullable: true, validators: Validators.required }),
    package: new FormControl({ value: "", disabled: true }, { nonNullable: true, validators: Validators.required }),
    technical_lead: new FormControl("", { nonNullable: true, validators: Validators.required }),
    equipment_category: new FormControl("", { nonNullable: true, validators: Validators.required }),
    manufacturer: new FormControl(
      { value: "", disabled: true },
      { nonNullable: true, validators: Validators.required },
    ),
    model: new FormControl({ value: "", disabled: true }, { nonNullable: true, validators: Validators.required }),
    standards: new FormControl<string[]>([], { nonNullable: true }),
    compliance_status: new FormControl("", { nonNullable: true, validators: Validators.required }),
    deviation_reason: new FormControl("", { nonNullable: true }),
    lead_time_weeks: new FormControl("", {
      nonNullable: true,
      validators: [Validators.required, Validators.min(1), Validators.max(52)],
    }),
    warranty_months: new FormControl("", {
      nonNullable: true,
      validators: [Validators.required, Validators.min(0), Validators.max(120)],
    }),
    equipment: new FormArray([equipmentRow()]),
    requirements: new FormArray<ReturnType<typeof requirementRow>>([]),
    attestation: new FormControl(false, { nonNullable: true }),
  });

  get equipment(): FormArray<ReturnType<typeof equipmentRow>> {
    return this.form.controls.equipment;
  }
  get requirements() {
    return this.form.controls.requirements;
  }

  constructor() {
    const c = this.form.controls;
    // Cascades: children reset and reload when their parent changes.
    c.tender.valueChanges.pipe(takeUntilDestroyed()).subscribe(async (tender) => {
      c.package.reset("");
      this.packages.set([]);
      if (!tender) return c.package.disable();
      this.loading.update((l) => ({ ...l, packages: true }));
      this.packages.set(await lookup("packages", { parent: tender }));
      this.loading.update((l) => ({ ...l, packages: false }));
      c.package.enable();
    });
    c.equipment_category.valueChanges.pipe(takeUntilDestroyed()).subscribe((category) => {
      c.manufacturer.reset("");
      if (category) c.manufacturer.enable();
      else c.manufacturer.disable();
    });
    c.manufacturer.valueChanges.pipe(takeUntilDestroyed()).subscribe(async (vendor) => {
      c.model.reset("");
      this.models.set([]);
      if (!vendor) return c.model.disable();
      this.loading.update((l) => ({ ...l, models: true }));
      this.models.set(await lookup("models", { parent: vendor }));
      this.loading.update((l) => ({ ...l, models: false }));
      c.model.enable();
    });
    c.compliance_status.valueChanges.pipe(takeUntilDestroyed()).subscribe((status) => {
      c.deviation_reason.setValidators(status === "deviation" ? [Validators.required, Validators.maxLength(500)] : []);
      c.deviation_reason.updateValueAndValidity();
    });
  }

  async ngAfterViewInit(): Promise<void> {
    const [standards, uoms, documents, requirements] = await Promise.all([
      lookup("standards", {}),
      lookup("uoms", {}),
      lookup("documents", {}),
      lookup("requirements", {}),
    ]);
    this.standards.set(standards);
    this.uoms.set(uoms);
    this.documents.set(documents);
    requirements.forEach((r) => this.requirements.push(requirementRow(r)));
    // Plug-and-play: the same SDK bundle as the React and Vue apps, plus the host's own add-row callback.
    this.assistant = mountAssistant({
      root: this.formEl().nativeElement,
      apiBase: "/assistant-api/v1",
      heading: "Bid assistant",
      container: this.dock().nativeElement, // docked beside the form, never over it
      suggestions: [
        "Water pump station tender, package A. Pump equipment, compliant, warranty 24 months.",
        "Lead time 6 weeks. Add a row to Equipment with quantity 2.",
        "Compliance status is deviation: the casing is cast iron instead of stainless steel.",
      ],
      grids: [
        { label: "Equipment", root: () => this.equipmentBody().nativeElement, addRow: () => this.addEquipmentRow() },
      ],
    });
  }

  ngOnDestroy(): void {
    this.assistant?.destroy();
  }

  addEquipmentRow(): void {
    this.equipment.push(equipmentRow());
    this.changes.markForCheck(); // zoneless: render now, also when called from outside an Angular event
  }

  removeEquipmentRow(index: number): void {
    this.equipment.removeAt(index);
  }

  visibleStandards(): LookupItem[] {
    const filter = this.standardsFilter().toLowerCase();
    return this.standards().filter((s) => !filter || s.label.toLowerCase().includes(filter) || this.isStandard(s.id));
  }

  isStandard(id: string): boolean {
    return this.form.controls.standards.value.includes(id);
  }

  toggleStandard(id: string, checked: boolean): void {
    const current = this.form.controls.standards.value;
    this.form.controls.standards.setValue(checked ? [...current, id] : current.filter((s) => s !== id));
    this.form.controls.standards.markAsDirty();
  }

  error(name: string): string | null {
    const server = this.serverErrors()[name];
    if (server) return server;
    const control = this.form.get(name);
    return control && control.touched && control.invalid ? "Required or out of range." : null;
  }

  async submit(): Promise<void> {
    this.form.markAllAsTouched();
    this.submitting.set(true);
    const raw = this.form.getRawValue();
    const payload = { ...raw, requirements: raw.requirements.map(({ statement: _, ...rest }) => rest) };
    const result = await submitForm("technical-bid", payload);
    this.submitting.set(false);
    if (result.ok) {
      this.outcome.set({ ok: true, text: result.reference });
      this.serverErrors.set({});
    } else {
      this.outcome.set({ ok: false, text: result.message });
      this.serverErrors.set(result.fields);
    }
  }
}
