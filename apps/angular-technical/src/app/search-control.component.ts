// The host app's reusable remote search control: a ControlValueAccessor rendering a WAI-ARIA combobox.
import { Component, forwardRef, input, signal } from "@angular/core";
import { type ControlValueAccessor, NG_VALUE_ACCESSOR } from "@angular/forms";
import { lookup, type LookupItem } from "./api";

let nextId = 0;

@Component({
  selector: "app-search-control",
  standalone: true,
  providers: [{ provide: NG_VALUE_ACCESSOR, useExisting: forwardRef(() => SearchControlComponent), multi: true }],
  template: `
    <div class="combo">
      <input
        [id]="inputId()"
        class="input"
        role="combobox"
        [attr.aria-controls]="listId"
        [attr.aria-expanded]="open()"
        aria-autocomplete="list"
        [attr.aria-required]="required() || null"
        [attr.aria-label]="ariaLabel() || null"
        [attr.data-value]="value()"
        [attr.data-lookup]="kind()"
        [attr.data-lookup-parent]="parent() || null"
        autocomplete="off"
        [disabled]="disabled()"
        [placeholder]="disabled() ? disabledHint() : 'Type ' + minChars() + '+ characters to search'"
        [value]="text()"
        (input)="onInput($event)"
        (keydown)="onKey($event)"
        (blur)="onBlur()"
      />
      <ul [id]="listId" role="listbox" class="combo-list" [hidden]="!open()" [attr.aria-busy]="busy() || null">
        @if (busy()) {
          <li class="combo-note">Searching…</li>
        } @else if (failed()) {
          <li class="combo-note" data-error>Search is unavailable. Try again.</li>
        } @else {
          @for (item of items(); track item.id; let i = $index) {
            <li
              role="option"
              class="combo-option"
              [attr.data-value]="item.id"
              [attr.aria-selected]="i === active()"
              (mousedown)="$event.preventDefault()"
              (click)="choose(item)"
            >
              <span data-option-label>{{ item.label }}</span>
              @if (item.detail) {
                <span class="detail" data-option-detail>{{ item.detail }}</span>
              }
            </li>
          } @empty {
            @if (text().trim().length >= minChars()) {
              <li class="combo-note" data-empty>No matches</li>
            }
          }
        }
      </ul>
    </div>
  `,
})
export class SearchControlComponent implements ControlValueAccessor {
  readonly kind = input.required<string>();
  readonly inputId = input.required<string>();
  readonly parent = input<string>("");
  readonly minChars = input(2);
  readonly required = input(false);
  readonly ariaLabel = input<string>("");
  readonly disabledHint = input("Not available yet");

  readonly listId = `search-list-${nextId++}`;
  readonly text = signal("");
  readonly value = signal("");
  readonly items = signal<LookupItem[]>([]);
  readonly open = signal(false);
  readonly busy = signal(false);
  readonly failed = signal(false);
  readonly active = signal(0);
  readonly disabled = signal(false);

  private onChange: (value: string) => void = () => undefined;
  private onTouched: () => void = () => undefined;
  private controller: AbortController | null = null;
  private timer: ReturnType<typeof setTimeout> | null = null;

  writeValue(value: string | null): void {
    this.value.set(value ?? "");
    if (!value) this.text.set("");
  }
  registerOnChange(fn: (value: string) => void): void {
    this.onChange = fn;
  }
  registerOnTouched(fn: () => void): void {
    this.onTouched = fn;
  }
  setDisabledState(disabled: boolean): void {
    this.disabled.set(disabled);
  }

  onInput(event: Event): void {
    const query = (event.target as HTMLInputElement).value;
    this.text.set(query);
    if (this.value()) {
      this.value.set("");
      this.onChange("");
    }
    this.search(query);
  }

  private search(query: string): void {
    if (this.timer) clearTimeout(this.timer);
    this.controller?.abort();
    if (query.trim().length < this.minChars()) {
      this.items.set([]);
      this.busy.set(false);
      this.open.set(query.length > 0);
      return;
    }
    this.busy.set(true);
    this.open.set(true);
    this.timer = setTimeout(async () => {
      const ctrl = new AbortController();
      this.controller = ctrl;
      try {
        const found = await lookup(this.kind(), { q: query.trim(), parent: this.parent() || undefined }, ctrl.signal);
        if (ctrl.signal.aborted) return;
        this.items.set(found);
        this.failed.set(false);
        this.active.set(0);
      } catch {
        if (!ctrl.signal.aborted) {
          this.items.set([]);
          this.failed.set(true);
        }
      } finally {
        if (!ctrl.signal.aborted) this.busy.set(false);
      }
    }, 250);
  }

  choose(item: LookupItem): void {
    this.text.set(item.label);
    this.value.set(item.id);
    this.open.set(false);
    this.onChange(item.id);
    this.onTouched();
  }

  onBlur(): void {
    this.onTouched();
    setTimeout(() => this.open.set(false), 150);
  }

  onKey(event: KeyboardEvent): void {
    if (!this.open()) return;
    const items = this.items();
    if (event.key === "ArrowDown") {
      event.preventDefault();
      this.active.set(Math.min(this.active() + 1, items.length - 1));
    } else if (event.key === "ArrowUp") {
      event.preventDefault();
      this.active.set(Math.max(this.active() - 1, 0));
    } else if (event.key === "Enter" && items[this.active()]) {
      event.preventDefault();
      this.choose(items[this.active()]!);
    } else if (event.key === "Escape") {
      this.open.set(false);
    }
  }
}
