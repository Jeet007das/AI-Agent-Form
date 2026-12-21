<script setup lang="ts">
// The host app's remote autocomplete (WAI-ARIA combobox + listbox).
import { ref, useId, watch } from "vue";
import { lookup, type LookupItem } from "./api";

const props = withDefaults(
  defineProps<{
    id: string;
    kind: string;
    modelValue: string;
    required?: boolean;
    minChars?: number;
    ariaLabel?: string;
  }>(),
  {
    required: false,
    minChars: 2,
    ariaLabel: undefined,
  },
);
const emit = defineEmits<{ "update:modelValue": [value: string]; picked: [item: LookupItem] }>();

const listId = useId();
const text = ref("");
const items = ref<LookupItem[]>([]);
const open = ref(false);
const busy = ref(false);
const failed = ref(false);
const active = ref(0);
let controller: AbortController | null = null;
let timer: ReturnType<typeof setTimeout> | null = null;

watch(
  () => props.modelValue,
  (value) => {
    if (!value && !open.value) text.value = "";
  },
);

function search(query: string) {
  if (timer) clearTimeout(timer);
  controller?.abort();
  if (query.trim().length < props.minChars) {
    items.value = [];
    busy.value = false;
    open.value = query.length > 0;
    return;
  }
  busy.value = true;
  open.value = true;
  timer = setTimeout(async () => {
    const ctrl = new AbortController();
    controller = ctrl;
    try {
      const found = await lookup(props.kind, { q: query.trim() }, ctrl.signal);
      if (ctrl.signal.aborted) return;
      items.value = found;
      failed.value = false;
      active.value = 0;
    } catch {
      if (!ctrl.signal.aborted) {
        items.value = [];
        failed.value = true;
      }
    } finally {
      if (!ctrl.signal.aborted) busy.value = false;
    }
  }, 250);
}

function onInput(event: Event) {
  text.value = (event.target as HTMLInputElement).value;
  if (props.modelValue) emit("update:modelValue", "");
  search(text.value);
}

function choose(item: LookupItem) {
  text.value = item.label;
  open.value = false;
  emit("update:modelValue", item.id);
  emit("picked", item);
}

function onBlur() {
  setTimeout(() => (open.value = false), 150);
}

function onKey(event: KeyboardEvent) {
  if (!open.value) return;
  if (event.key === "ArrowDown") {
    event.preventDefault();
    active.value = Math.min(active.value + 1, items.value.length - 1);
  } else if (event.key === "ArrowUp") {
    event.preventDefault();
    active.value = Math.max(active.value - 1, 0);
  } else if (event.key === "Enter" && items.value[active.value]) {
    event.preventDefault();
    choose(items.value[active.value]!);
  } else if (event.key === "Escape") open.value = false;
}
</script>

<template>
  <div class="combo">
    <input
      :id="id"
      class="input"
      role="combobox"
      :aria-controls="listId"
      :aria-expanded="open"
      aria-autocomplete="list"
      :aria-required="required || undefined"
      :aria-label="ariaLabel"
      :data-value="modelValue"
      :data-lookup="kind"
      autocomplete="off"
      :placeholder="`Type ${minChars}+ characters to search`"
      :value="text"
      @input="onInput"
      @keydown="onKey"
      @blur="onBlur"
    />
    <ul :id="listId" role="listbox" class="combo-list" :hidden="!open" :aria-busy="busy || undefined">
      <li v-if="busy" class="combo-note">Searching…</li>
      <li v-else-if="failed" class="combo-note" data-error>Search is unavailable. Try again.</li>
      <li v-else-if="open && !items.length && text.trim().length >= minChars" class="combo-note" data-empty>
        No matches
      </li>
      <template v-if="!busy">
        <li
          v-for="(item, index) in items"
          :key="item.id"
          role="option"
          :data-value="item.id"
          :aria-selected="index === active"
          class="combo-option"
          @mousedown.prevent
          @click="choose(item)"
        >
          <span data-option-label>{{ item.label }}</span>
          <span v-if="item.detail" class="detail" data-option-detail>{{ item.detail }}</span>
        </li>
      </template>
    </ul>
  </div>
</template>
