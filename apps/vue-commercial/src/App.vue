<script setup lang="ts">
// Form C: commercial bid / BOQ. An ordinary Vue 3 app; the assistant is mounted on its form root.
import { computed, nextTick, onBeforeUnmount, onMounted, reactive, ref, watch } from "vue";
import { mountAssistant, type AssistantHandle } from "@form-assistant/ui";
import { lookup, submitForm, type LookupItem } from "./api";
import Combobox from "./Combobox.vue";
import { display, formatCents, lineAmount, totals } from "./money";

const RELEASE = import.meta.env.VITE_RELEASE === "B" ? "B" : "A";
const PAYMENT_TERMS = RELEASE === "B" ? ["30", "40", "60"] : ["30", "45", "60"];

interface BoqLine {
  key: string;
  item: string;
  quantity: string;
  uom: string;
  rate: string;
  tax_code: string;
}

const form = reactive({
  tender: "",
  supplier: "",
  currency: "",
  payment_terms: "",
  tax_region: "",
  discount_type: "none",
  discount_rate: "",
  shipping_mode: "",
  delivery_location: "",
});
const lines = ref<BoqLine[]>([]);
const taxRegions = ref<LookupItem[]>([]);
const taxCodes = ref<LookupItem[]>([]);
const uoms = ref<LookupItem[]>([]);
const loadingCodes = ref(false);
const errors = ref<Record<string, string>>({});
const outcome = ref<{ ok: boolean; text: string } | null>(null);
const submitting = ref(false);
const formEl = ref<HTMLFormElement | null>(null);
const dockEl = ref<HTMLElement | null>(null);
const linesEl = ref<HTMLElement | null>(null);
let nextKey = 1;
let assistant: AssistantHandle | null = null;

onMounted(async () => {
  [taxRegions.value, uoms.value] = await Promise.all([lookup("tax_regions", {}), lookup("uoms", {})]);
  assistant = mountAssistant({
    root: formEl.value!,
    apiBase: "/assistant-api/v1",
    heading: "Bid assistant",
    container: dockEl.value!, // docked beside the form, never over it
    suggestions: [
      "Add 12 units of P-200 at INR 45,000 each, tax region West Bengal, tax code GST18.",
      "Currency INR, payment in 30 days, shipping by road.",
    ],
    grids: [{ label: "BOQ lines", root: () => linesEl.value, addRow: addLine }],
  });
});
onBeforeUnmount(() => assistant?.destroy());

// Cascade: tax codes depend on the tax region; changing the region clears every line's tax code.
watch(
  () => form.tax_region,
  async (region) => {
    lines.value.forEach((line) => (line.tax_code = ""));
    taxCodes.value = [];
    if (!region) return;
    loadingCodes.value = true;
    try {
      taxCodes.value = await lookup("tax_codes", { parent: region });
    } finally {
      loadingCodes.value = false;
    }
  },
);

async function addLine() {
  lines.value.push({ key: `L${nextKey++}`, item: "", quantity: "", uom: "", rate: "", tax_code: "" });
  await nextTick();
}

function removeLine(key: string) {
  lines.value = lines.value.filter((line) => line.key !== key);
}

function onItemPicked(line: BoqLine, item: LookupItem) {
  if (!line.uom && item.attrs?.uom) line.uom = item.attrs.uom; // host default: the catalogue's unit
}

const taxRate = (code: string) => taxCodes.value.find((t) => t.id === code)?.attrs?.rate ?? null;
const priced = computed(() =>
  lines.value.map((line) => ({ quantity: line.quantity, rate: line.rate, taxRate: taxRate(line.tax_code) })),
);
const sums = computed(() => totals(priced.value, form.discount_type, form.discount_rate));
const amountOf = (line: BoqLine) => {
  const amount = lineAmount({ quantity: line.quantity, rate: line.rate, taxRate: null });
  return amount === null ? "—" : display(amount, form.currency);
};

async function onSubmit() {
  submitting.value = true;
  errors.value = {};
  const payload = {
    ...form,
    lines: lines.value.map(({ key, ...rest }) => ({ row_key: key, ...rest })),
    totals: {
      taxable: formatCents(sums.value.taxable),
      discount: formatCents(sums.value.discount),
      tax: formatCents(sums.value.tax),
      grand_total: formatCents(sums.value.grand),
    },
  };
  if (form.discount_type === "none") (payload as Record<string, unknown>).discount_rate = "";
  const result = await submitForm("commercial-bid", RELEASE, payload);
  submitting.value = false;
  if (result.ok) {
    outcome.value = { ok: true, text: result.reference };
  } else {
    outcome.value = { ok: false, text: result.message };
    errors.value = result.fields;
  }
}
</script>

<template>
  <header class="appbar">
    <a class="brand" href="/"><span class="brand-mark" aria-hidden="true"></span>Tender Desk</a>
    <nav class="appnav" aria-label="Forms">
      <a :href="RELEASE === 'B' ? '/react-b/' : '/react/'">Tender overview</a>
      <a href="/angular/">Technical bid</a>
      <a :href="RELEASE === 'B' ? '/vue-b/' : '/vue/'" aria-current="page">Commercial bid</a>
    </nav>
    <span class="release">Release {{ RELEASE }}</span>
  </header>
  <div class="workspace">
    <main class="page">
      <div class="crumbs">Tenders / Bids / Commercial</div>
      <h1 id="form-title" class="page-title">Commercial bid</h1>
      <p class="page-lead">
        Price the bill of quantities. Line amounts, tax and totals are calculated by Tender Desk and checked again on
        submission.
      </p>
      <div v-if="outcome?.ok" class="banner ok" role="status">
        <div>
          <strong>Submitted</strong>Reference <code>{{ outcome.text }}</code>
        </div>
      </div>
      <div v-else-if="outcome" class="banner bad" role="alert">
        <div><strong>Not submitted</strong>{{ outcome.text }}</div>
      </div>

      <form id="commercial-form" ref="formEl" aria-labelledby="form-title" novalidate @submit.prevent="onSubmit">
        <section class="section" aria-label="Bid">
          <h2>Bid</h2>
          <div class="grid">
            <div class="field">
              <label for="tender">Tender<span class="req" aria-hidden="true">*</span></label>
              <Combobox id="tender" v-model="form.tender" kind="tenders" required />
              <span v-if="errors.tender" class="error">{{ errors.tender }}</span>
            </div>
            <div class="field">
              <label for="supplier">Supplier<span class="req" aria-hidden="true">*</span></label>
              <Combobox id="supplier" v-model="form.supplier" kind="suppliers" required />
              <span v-if="errors.supplier" class="error">{{ errors.supplier }}</span>
            </div>
            <div class="field">
              <label for="currency">Currency<span class="req" aria-hidden="true">*</span></label>
              <select id="currency" v-model="form.currency" class="input" required>
                <option value="">Choose…</option>
                <option value="INR">INR</option>
                <option value="USD">USD</option>
                <option value="EUR">EUR</option>
              </select>
            </div>
            <div class="field">
              <label for="payment_terms">Payment terms<span class="req" aria-hidden="true">*</span></label>
              <select id="payment_terms" v-model="form.payment_terms" class="input" required>
                <option value="">Choose…</option>
                <option v-for="days in PAYMENT_TERMS" :key="days" :value="days">{{ days }} days</option>
              </select>
              <span v-if="errors.payment_terms" class="error">{{ errors.payment_terms }}</span>
            </div>
            <div class="field">
              <label for="tax_region">Tax region<span class="req" aria-hidden="true">*</span></label>
              <select id="tax_region" v-model="form.tax_region" class="input" required>
                <option value="">Choose…</option>
                <option v-for="region in taxRegions" :key="region.id" :value="region.id">{{ region.label }}</option>
              </select>
            </div>
            <div class="field">
              <label for="discount_type">Discount</label>
              <select id="discount_type" v-model="form.discount_type" class="input">
                <option value="none">No discount</option>
                <option value="percent">Percentage</option>
                <option value="flat">Flat amount</option>
              </select>
            </div>
            <div v-if="form.discount_type !== 'none'" class="field">
              <label for="discount_rate"
                >{{ form.discount_type === "percent" ? "Discount rate (%)" : "Discount amount"
                }}<span class="req" aria-hidden="true">*</span></label
              >
              <input id="discount_rate" v-model="form.discount_rate" class="input" inputmode="decimal" required />
              <span v-if="errors.discount_rate" class="error">{{ errors.discount_rate }}</span>
            </div>
          </div>
        </section>

        <section class="section" aria-label="Bill of quantities">
          <h2>Bill of quantities</h2>
          <div class="table-wrap">
            <table class="table" aria-label="BOQ lines">
              <thead>
                <tr>
                  <th scope="col">Item</th>
                  <th scope="col">Quantity</th>
                  <th scope="col">UOM</th>
                  <th scope="col">Rate</th>
                  <th scope="col">Tax code</th>
                  <th scope="col" class="num">Amount</th>
                  <th scope="col"><span class="sr-only">Remove</span></th>
                </tr>
              </thead>
              <tbody ref="linesEl">
                <tr v-for="line in lines" :key="line.key" :data-row-key="line.key">
                  <td style="min-width: 220px">
                    <Combobox
                      :id="`item-${line.key}`"
                      v-model="line.item"
                      kind="catalog"
                      required
                      @picked="(item) => onItemPicked(line, item)"
                    />
                  </td>
                  <td>
                    <input v-model="line.quantity" class="input" inputmode="decimal" required style="width: 90px" />
                  </td>
                  <td>
                    <select v-model="line.uom" class="input" required style="width: 96px">
                      <option value="">—</option>
                      <option v-for="u in uoms" :key="u.id" :value="u.id">{{ u.label }}</option>
                    </select>
                  </td>
                  <td><input v-model="line.rate" class="input" inputmode="decimal" required style="width: 120px" /></td>
                  <td>
                    <select
                      v-model="line.tax_code"
                      class="input"
                      required
                      :disabled="!form.tax_region || loadingCodes"
                      :aria-busy="loadingCodes || undefined"
                      style="width: 140px"
                    >
                      <option value="">{{ form.tax_region ? "Choose…" : "Pick a tax region" }}</option>
                      <option v-for="code in taxCodes" :key="code.id" :value="code.id">{{ code.label }}</option>
                    </select>
                  </td>
                  <td class="num">{{ amountOf(line) }}</td>
                  <td>
                    <button type="button" class="icon-btn" aria-label="Remove line" @click="removeLine(line.key)">
                      ×
                    </button>
                  </td>
                </tr>
                <tr v-if="!lines.length">
                  <td colspan="7" class="hint">No lines yet.</td>
                </tr>
              </tbody>
            </table>
          </div>
          <button type="button" class="link-btn" @click="addLine">+ Add line</button>
          <span v-if="errors.lines" class="error" style="margin-left: 12px">{{ errors.lines }}</span>
          <dl class="totals" aria-label="Totals">
            <dt>Taxable value</dt>
            <dd>{{ display(sums.taxable, form.currency) }}</dd>
            <dt>Discount</dt>
            <dd>{{ display(sums.discount, form.currency) }}</dd>
            <dt>Tax</dt>
            <dd>{{ display(sums.tax, form.currency) }}</dd>
            <dt class="grand">Grand total</dt>
            <dd class="grand">{{ display(sums.grand, form.currency) }}</dd>
          </dl>
          <span v-if="errors.totals" class="error">{{ errors.totals }}</span>
        </section>

        <section class="section" aria-label="Delivery">
          <h2>Delivery</h2>
          <div class="grid">
            <div class="field">
              <label for="shipping_mode">Shipping mode<span class="req" aria-hidden="true">*</span></label>
              <select id="shipping_mode" v-model="form.shipping_mode" class="input" required>
                <option value="">Choose…</option>
                <option value="road">Road</option>
                <option value="rail">Rail</option>
                <option value="sea">Sea</option>
                <option value="air">Air</option>
              </select>
            </div>
            <div class="field">
              <label for="delivery_location">Delivery location<span class="req" aria-hidden="true">*</span></label>
              <Combobox id="delivery_location" v-model="form.delivery_location" kind="addresses" required />
            </div>
          </div>
        </section>

        <div class="actionbar">
          <div class="actionbar-inner">
            <span class="status">{{
              submitting ? "Submitting…" : `Grand total ${display(sums.grand, form.currency)}`
            }}</span>
            <button type="submit" class="btn btn-primary" :disabled="submitting">Submit bid</button>
          </div>
        </div>
      </form>
    </main>
    <aside ref="dockEl" class="dock" aria-label="Assistant"></aside>
  </div>
</template>

<style>
.sr-only {
  position: absolute;
  width: 1px;
  height: 1px;
  overflow: hidden;
  clip: rect(0 0 0 0);
}
</style>
