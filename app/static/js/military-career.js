/* One server result drives all charts, cards and tables. No financial data in localStorage. */
(() => {
    "use strict";
    const config = JSON.parse(document.getElementById("career-config").textContent);
    const $ = id => document.getElementById(`career-${id}`);
    const clone = value => JSON.parse(JSON.stringify(value));
    let state = clone(config.initial), result = null, revision = 0, timer, pending;
    let savedNames = [];
    let savedId = null, dirty = false, wealthChart, flowChart, payChart, brokerageChart, saving = false;
    const colors = window.LanternColors.series.slice(0, 4);
    const dollars = value => new Intl.NumberFormat("en-US", {style: "currency", currency: "USD", maximumFractionDigits: 0}).format(value);
    const exactDollars = value => new Intl.NumberFormat("en-US", {style: "currency", currency: "USD"}).format(value);
    const node = (tag, text, className) => {
        const element = document.createElement(tag);
        if (text !== undefined) element.textContent = text;
        if (className) element.className = className;
        return element;
    };
    function get(path) { return path.split(".").reduce((value, key) => value[key], state); }
    function set(path, value) {
        const keys = path.split(".");
        const leaf = keys.pop();
        keys.reduce((current, key) => current[key], state)[leaf] = value;
    }
    function control(field, path) {
        const element = node(field.type === "select" ? "select" : "input");
        element.id = `career-field-${path.replaceAll(".", "-")}`;
        element.dataset.path = path;
        element.className = `${field.type === "select" ? "select" : "input"} input-bordered select-bordered input-sm select-sm`;
        element.setAttribute("aria-label", field.label);
        if (field.type === "select") {
            element.append(new Option("Choose…", ""));
            field.options.forEach(value => element.append(new Option(field.key === "pay_mode" ? (value === "table" ? "Automatic · DFAS 2026" : "Manual override") : value, value)));
            if (field.key === "rank" && get(path) && !field.options.includes(get(path))) element.append(new Option(`${get(path)} (saved manual label)`, get(path)));
            element.required = !field.optional;
        } else {
            element.type = field.type;
            if (field.type === "number") {
                element.min = field.min; element.max = field.max; element.step = field.step;
                element.required = !field.optional;
            } else element.maxLength = 500;
        }
        element.value = get(path) ?? "";
        if (field.help) {
            element.title = field.help;
            element.setAttribute("aria-describedby", `career-help-${path.replaceAll(".", "-")}`);
        }
        return element;
    }
    function fieldEditor(field, path, compact = false) {
        const label = node("label", undefined, "career-field");
        label.append(node("span", field.label, "text-sm font-medium"), control(field, path));
        if (field.help) {
            const help = node("span", field.help, "career-help");
            help.id = `career-help-${path.replaceAll(".", "-")}`;
            if (compact) { const details = node("details"); details.append(node("summary", "Help", "career-help cursor-pointer"), help); label.append(details); }
            else label.append(help);
        }
        return label;
    }
    function payYears() { return state.profile.pay_service_years ?? state.profile.service_years; }
    function tablePay(grade, years) {
        if (years === null || !Number.isFinite(Number(years)) || Number(years) < 0 || !config.payTable.rates[grade]) return null;
        if (grade === "E-1" && Number(state.profile.service_years ?? years) < 4 / 12) return 2225.70;
        let index = 0;
        config.payTable.thresholds.forEach((year, i) => { if (Number(years) >= year) index = i; });
        const value = config.payTable.rates[grade][index];
        return value === null ? null : Number(value);
    }
    function updatePayPreview() {
        const tableMode = state.military.pay_mode === "table";
        const amount = tablePay(state.profile.rank, payYears());
        const output = $("pay-preview");
        if (output) {
            const annualRaises = Math.max(0, Number(state.as_of.slice(0, 4)) - config.payTable.year);
            output.textContent = !tableMode ? `Manual basic pay: ${exactDollars(state.military.basic_pay || 0)} / month. Saved manual assumptions are preserved.`
                : state.profile.component && state.profile.component !== "Active duty" ? "Choose manual pay for Guard/Reserve. The monthly table represents full active-duty pay."
                : amount === null ? "Choose your grade and enter service credit to see monthly basic pay. Unpublished grade/service combinations cannot be calculated."
                : `${state.profile.rank} · ${Number(payYears()).toFixed(2)} years for pay · ${exactDollars(amount * (1 + Number(state.assumptions.pay_growth) / 100) ** annualRaises)} / month${annualRaises ? " (projected from 2026)" : " (2026 DFAS)"}`;
        }
        ["basic_pay", "promotion_years", "promotion_raise"].forEach(key => {
            const input = document.querySelector(`[data-path="military.${key}"]`);
            if (tableMode && state.military[key] === null) { state.military[key] = 0; if (input) input.value = 0; }
            if (input) { input.disabled = tableMode; input.closest("label").hidden = tableMode; }
        });
        document.querySelectorAll("[data-timeline]").forEach(element => { element.hidden = !tableMode; });
        document.querySelectorAll("[data-path*='.promotions.']").forEach(element => { element.disabled = !tableMode; });
        updateTimelines();
    }
    function sharedForm() {
        $("shared").replaceChildren();
        config.groups.forEach(([key, title, fields]) => {
            const details = node("details", undefined, "card bg-base-100 shadow p-4");
            details.open = key === "profile";
            details.append(node("summary", key === "profile" ? "1 · Your service & pay" : title, "font-semibold cursor-pointer"));
            const body = node("div", undefined, "space-y-4 mt-4");
            const extra = node("details");
            extra.append(node("summary", "Household & service details", "text-sm cursor-pointer"));
            const extraBody = node("div", undefined, "space-y-4 mt-3"); extra.append(extraBody);
            fields.forEach(field => {
                if (key === "military" && field.key === "pay_mode") return;
                const primary = ["branch", "component", "rank", "age", "service_years", "retirement_system"];
                const target = key === "profile" && !primary.includes(field.key) ? extraBody : body;
                target.append(fieldEditor(field, `${key}.${field.key}`, key === "profile"));
            });
            if (key === "profile") {
                const mode = config.groups.find(g => g[0] === "military")[2].find(f => f.key === "pay_mode");
                body.append(fieldEditor(mode, "military.pay_mode", true));
                const preview = node("output", "", "career-pay-preview text-sm block"); preview.id = "career-pay-preview"; preview.setAttribute("aria-live", "polite"); body.append(preview);
                const source = node("a", "2026 DFAS pay table · effective January 1", "link career-help"); source.href = config.payTable.sources[1]; body.append(source, extra);
            }
            details.append(body); $("shared").append(details);
        });
        updatePayPreview();
    }
    function scenarioForm() {
        $("paths").replaceChildren();
        state.scenarios.forEach((scenario, index) => {
            const card = node("section", undefined, "career-path space-y-4");
            const heading = node("div", undefined, "flex items-center justify-between gap-2");
            heading.append(node("h3", `Path ${index + 1}`, "font-semibold"));
            if (state.scenarios.length > 2) {
                const remove = node("button", "Remove", "btn btn-ghost btn-xs ml-2");
                remove.type = "button";
                remove.addEventListener("click", () => { state.scenarios.splice(index, 1); scenarioForm(); changed(); });
                heading.append(remove);
            }
            card.append(heading);
            const primary = node("div", undefined, "career-fields");
            const advanced = node("details"); advanced.append(node("summary", "More job, household & benefit assumptions", "text-sm cursor-pointer"));
            const advancedBody = node("div", undefined, "space-y-4 mt-3"); advanced.append(advancedBody);
            config.scenarioFields.forEach(field => {
                const path = `scenarios.${index}.${field.key}`;
                const primaryKeys = ["name", "path", "exit_years", "salary", "spending", "civilian_spending", "military_brokerage_pct", "civilian_brokerage_pct"];
                const shortLabels = {spending: "Living costs while serving ($/mo)", civilian_spending: "Living costs after leaving ($/mo)", salary: "Starting civilian salary ($/yr)"};
                const shownField = field.key === "exit_years" ? {...field, label: "Leave at total service (years)", max: 60, help: "Total creditable service at departure, not years from today. Use 20 or more for active retirement."} : {...field, label: shortLabels[field.key] || field.label};
                const editor = fieldEditor(shownField, path, primaryKeys.includes(field.key));
                if (["name", "path"].includes(field.key)) editor.style.gridColumn = "1 / -1";
                if (field.key === "exit_years") {
                    const input = editor.querySelector("input"); input.dataset.totalService = "true";
                    input.value = scenario.exit_years === null || state.profile.service_years === null ? "" : Number(state.profile.service_years) + Number(scenario.exit_years);
                }
                editor.querySelector("input,select").setAttribute("aria-label", `Path ${index + 1}: ${shownField.label}`);
                if (field.key.startsWith("reserve_")) editor.dataset.reserveField = index;
                (primaryKeys.includes(field.key) ? primary : advancedBody).append(editor);
            });
            card.append(primary, promotionEditor(index), advanced);
            $("paths").append(card);
        });
        $("add").disabled = state.scenarios.length >= 4;
        updatePayPreview();
    }
    function promotionEditor(index) {
        const section = node("div", undefined, "space-y-2"); section.dataset.timeline = index;
        section.append(node("h4", "Promotion timeline", "font-semibold text-sm"));
        section.append(node("p", "Enter total years of service for pay when each new grade starts. Empty means you keep your current grade.", "career-help"));
        const scroll = node("div", undefined, "overflow-x-auto");
        const table = node("table", undefined, "career-timeline");
        const head = node("thead"), tr = node("tr");
        ["Grade", "Starts at YOS", "Years here (future)", ""].forEach(text => tr.append(node("th", text))); head.append(tr); table.append(head);
        const body = node("tbody"), current = node("tr"); current.dataset.currentGrade = index;
        current.append(node("td", state.profile.rank || "Current"), node("td", "Now"), node("td", "—"), node("td", "")); body.append(current);
        state.scenarios[index].promotions.forEach((promotion, position) => {
            const row = node("tr");
            const gradeCell = node("td"), yearCell = node("td"), removeCell = node("td");
            gradeCell.append(control({key: "grade", label: `Path ${index + 1}, promotion ${position + 1}: grade`, type: "select", options: config.payTable.grades}, `scenarios.${index}.promotions.${position}.grade`));
            yearCell.append(control({key: "service_years", label: `Path ${index + 1}, promotion ${position + 1}: total years of service`, type: "number", min: 0, max: 60, step: "any"}, `scenarios.${index}.promotions.${position}.service_years`));
            const duration = node("td", "—"); duration.dataset.duration = `${index}.${position}`;
            const remove = node("button", "×", "btn btn-ghost btn-xs"); remove.type = "button"; remove.setAttribute("aria-label", `Remove promotion ${position + 1} from path ${index + 1}`);
            remove.addEventListener("click", () => { state.scenarios[index].promotions.splice(position, 1); scenarioForm(); changed(); }); removeCell.append(remove);
            row.append(gradeCell, yearCell, duration, removeCell); body.append(row);
        });
        table.append(body); scroll.append(table); section.append(scroll);
        const add = node("button", "+ Add promotion", "btn btn-outline btn-sm"); add.type = "button"; add.disabled = state.scenarios[index].promotions.length >= 20;
        add.addEventListener("click", () => {
            const last = state.scenarios[index].promotions.at(-1);
            const previousGrade = last?.grade || state.profile.rank;
            const match = previousGrade.match(/^([EWO])-(\d+)/);
            const next = match ? `${match[1]}-${Number(match[2]) + 1}` : "";
            state.scenarios[index].promotions.push({grade: config.payTable.grades.includes(next) ? next : "", service_years: Number(last?.service_years ?? payYears() ?? 0) + 2});
            scenarioForm(); changed();
        });
        section.append(add); return section;
    }
    function updateTimelines() {
        state.scenarios.forEach((scenario, index) => {
            const start = payYears(), end = start === null || scenario.exit_years === null ? null : Number(start) + Number(scenario.exit_years);
            const duration = (from, to) => end === null || from === null || to === null ? "—" : Number(from) >= end ? "After departure" : `${Math.max(0, Math.min(Number(to), end) - Number(from)).toFixed(1)} yr`;
            const current = document.querySelector(`[data-current-grade="${index}"]`);
            if (current) { current.children[0].textContent = state.profile.rank || "Current"; current.children[2].textContent = duration(start, scenario.promotions[0]?.service_years ?? end); }
            scenario.promotions.forEach((event, position) => {
                const cell = document.querySelector(`[data-duration="${index}.${position}"]`);
                if (cell) cell.textContent = duration(event.service_years, scenario.promotions[position + 1]?.service_years ?? end);
            });
            document.querySelectorAll(`[data-reserve-field="${index}"]`).forEach(element => {
                element.hidden = scenario.path !== "Guard/Reserve";
                const input = element.querySelector("input");
                if (input) {
                    input.disabled = element.hidden;
                    const key = input.dataset.path.split(".").at(-1);
                    if (element.hidden && scenario[key] === null) { scenario[key] = config.scenarioFields.find(f => f.key === key).default; input.value = scenario[key]; }
                }
            });
        });
    }
    function markDirty() { dirty = true; $("save-status").textContent = "Unsaved changes"; }
    function invalidate() {
        revision += 1;
        clearTimeout(timer);
        if (pending) pending.abort();
        $("results").dataset.stale = "true";
        $("errors").replaceChildren();
        document.querySelectorAll("[data-path]").forEach(el => el.removeAttribute("aria-invalid"));
    }
    function changed() {
        markDirty(); invalidate();
        $("status").textContent = "Inputs changed — results are out of date. Recalculating…";
        timer = setTimeout(calculate, 350);
    }
    $("page").addEventListener("input", event => {
        const input = event.target;
        if (!input.dataset.path) return;
        const previousService = state.profile.service_years;
        let value = input.type === "number" ? (input.value === "" ? null : Number(input.value)) : input.value;
        if (input.dataset.totalService && value !== null) value -= Number(state.profile.service_years || 0);
        set(input.dataset.path, value);
        if (input.dataset.path === "profile.service_years" && value !== null) {
            state.scenarios.forEach((scenario, index) => {
                const exit = document.querySelector(`[data-path="scenarios.${index}.exit_years"]`);
                if (scenario.exit_years === null) scenario.exit_years = scenario.path === "Active retirement" ? Math.max(0, 20 - value) : 0;
                else if (previousService !== null) scenario.exit_years = Number(scenario.exit_years) + Number(previousService) - value;
                else if (exit?.value) scenario.exit_years = Number(exit.value) - value;
                if (exit) exit.value = value + Number(scenario.exit_years);
            });
        }
        if (input.dataset.path === "military.pay_mode" && value === "manual" && !Number(state.military.basic_pay)) {
            const amount = tablePay(state.profile.rank, payYears());
            if (amount !== null) {
                state.military.basic_pay = amount * (1 + Number(state.assumptions.pay_growth) / 100) ** Math.max(0, Number(state.as_of.slice(0, 4)) - config.payTable.year);
                document.querySelector('[data-path="military.basic_pay"]').value = state.military.basic_pay.toFixed(2);
            }
        }
        updatePayPreview();
        changed();
    });
    $("name").addEventListener("input", () => { state.name = $("name").value; changed(); });

    async function request(url, options = {}) {
        const response = await fetch(`/military-career${url}`, {...options, headers: {"Content-Type": "application/json", ...options.headers}});
        if (response.redirected || response.headers.get("content-type")?.includes("text/html")) throw new Error("Your session may have expired. Reload the page to sign in.");
        const data = await response.json();
        if (!response.ok) {
            const error = new Error(typeof data.detail === "string" ? data.detail : "Check the highlighted inputs.");
            error.details = Array.isArray(data.detail) ? data.detail : [];
            throw error;
        }
        return data;
    }
    function errors(error) {
        $("status").textContent = error.message;
        $("errors").replaceChildren();
        (error.details || []).forEach(item => {
            const path = item.loc.filter(key => key !== "body").join(".");
            const input = Array.from(document.querySelectorAll("[data-path]")).find(el => el.dataset.path === path);
            if (input) input.setAttribute("aria-invalid", "true");
            const li = node("li");
            const button = node("button", `${input?.getAttribute("aria-label") || path || "Comparison"}: ${item.msg}`, "link text-left");
            button.type = "button";
            button.addEventListener("click", () => reveal(input));
            li.append(button); $("errors").append(li);
        });
    }
    function reveal(input) {
        if (!input) return;
        let parent = input.parentElement;
        while (parent) { if (parent.tagName === "DETAILS") parent.open = true; parent = parent.parentElement; }
        input.focus();
    }
    function isValid() {
        const invalid = Array.from(document.querySelectorAll("[data-path]")).filter(input => !input.checkValidity());
        if (invalid.length) {
            $("status").textContent = `Complete or correct ${invalid.length} input${invalid.length === 1 ? "" : "s"} to calculate. Existing results are out of date.`;
            $("errors").replaceChildren();
            invalid.slice(0, 12).forEach(input => {
                const li = node("li");
                const button = node("button", input.getAttribute("aria-label"), "link");
                button.type = "button";
                button.addEventListener("click", () => { reveal(input); input.reportValidity(); });
                li.append(button); $("errors").append(li);
            });
            return false;
        }
        return true;
    }
    function hasMonths(data) { return data.scenarios.every(scenario => Array.isArray(scenario.months)); }
    function wantsMonthly() { return $("frequency").value === "months"; }
    async function calculate() {
        if (!isValid()) return;
        const current = revision;
        pending = new AbortController();
        $("status").textContent = "Calculating all paths…";
        try {
            // Monthly rows are ~12x the annual payload; fetch them only for the Monthly view.
            const data = await request(`/calculate?monthly=${wantsMonthly()}`, {method: "POST", body: JSON.stringify(state), signal: pending.signal});
            if (current !== revision) return;
            result = data;
            $("results").hidden = false; $("results").dataset.stale = "false";
            $("status").textContent = "Charts and tables are up to date with your inputs.";
            renderResults();
        } catch (error) { if (error.name !== "AbortError" && current === revision) errors(error); }
    }
    function chart(existing, id, datasets, labels) {
        if (existing) { existing.data = {labels, datasets}; existing.update("none"); return existing; }
        return new Chart($(id), {type: "line", data: {labels, datasets}, options: {
            responsive: true, maintainAspectRatio: false, animation: false,
            interaction: {mode: "index", intersect: false},
            plugins: {legend: {position: "bottom"}, tooltip: {callbacks: {label: ctx => `${ctx.dataset.label}${ctx.dataset.grades ? ` (${ctx.dataset.grades[ctx.dataIndex]})` : ""}: ${dollars(ctx.parsed.y)}`}}},
            scales: {y: {ticks: {callback: value => dollars(value)}}, x: {title: {display: true, text: "Age"}}},
        }});
    }
    function renderResults() {
        if (!result) return;
        if (wantsMonthly() && !hasMonths(result)) return;  // monthly rows are still loading
        const real = $("real").checked, balance = real ? "real" : "nominal", flow = real ? "real_flow" : "flow";
        const frequency = $("frequency").value;
        const unit = real ? "today's dollars" : "future dollars";
        $("result-label").textContent = `Baseline ${result.as_of} · ${unit}`;
        $("summary").replaceChildren(); $("tables").replaceChildren();
        const labels = result.scenarios[0][frequency].map(row => Number(row.age.toFixed(1)));
        const wealth = [], cashFlow = [], basicPay = [], brokerage = [];
        result.scenarios.forEach((scenario, index) => {
            const rows = scenario[frequency], final = scenario.rows.at(-1)[balance];
            const card = node("div", undefined, "card bg-base-100 shadow");
            const body = node("div", undefined, "card-body");
            body.append(node("h3", scenario.name, "font-semibold"), node("p", `Ending net worth · ${unit}`, "career-help"), node("p", dollars(final.net_worth), "text-2xl font-bold"));
            body.append(node("p", `Accessible assets: ${dollars(final.liquid)}`, "text-sm"));
            body.append(node("p", `Includes brokerage: ${dollars(final.brokerage)} · Cash / unallocated: ${dollars(final.cash)}`, "text-sm"));
            const invested = scenario.rows.reduce((total, row) => total + row[flow].brokerage_contribution, 0);
            const missed = scenario.rows.reduce((total, row) => total + row[flow].brokerage_unfunded, 0);
            body.append(node("p", `Total new brokerage contributions: ${dollars(invested)}`, "text-sm"));
            if (missed > .01) body.append(node("p", `Brokerage target not funded: ${dollars(missed)}. Monthly surplus was insufficient; this is not unpaid spending or debt.`, "career-help"));
            body.append(node("p", `Retirement assets: ${dollars(final.traditional + final.roth)} before withdrawal taxes`, "text-sm"));
            if (scenario.pension_start_age !== null) body.append(node("p", `Monthly pension at age ${scenario.pension_start_age.toFixed(1)}: ${dollars(real ? scenario.monthly_pension_real : scenario.monthly_pension_nominal)} before income tax, after survivor premium`, "text-sm"));
            if (scenario.first_shortfall_age !== null) body.append(node("p", `Unfunded spending begins at age ${scenario.first_shortfall_age.toFixed(1)}. Cumulative shortfall: ${dollars(final.cumulative_shortfall)}.`, "text-sm text-error"));
            scenario.warnings.forEach(warning => body.append(node("p", warning, "career-help")));
            card.append(body); $("summary").append(card);
            const dataset = {label: scenario.name, borderColor: colors[index], backgroundColor: colors[index], pointRadius: 0, borderWidth: 2, tension: .1};
            wealth.push({...dataset, data: rows.map(row => row[balance].net_worth)});
            brokerage.push({...dataset, data: rows.map(row => row[balance].brokerage)});
            cashFlow.push({...dataset, data: rows.map(row => row[flow].surplus)});
            basicPay.push({...dataset, stepped: true, grades: rows.map(row => row.grade), data: rows.map(row => row[balance].basic_pay)});
            const details = node("details"); details.open = index === 0;
            details.append(node("summary", `${scenario.name} · ${unit}`, "font-semibold cursor-pointer"));
            const wrapper = node("div", undefined, "overflow-x-auto mt-3");
            const table = node("table", undefined, "table table-xs career-output");
            const columns = [
                ["Age", null, "age"], ["Grade at period end", null, "grade"], ["Monthly basic pay at period end", balance, "basic_pay"], ["Earnings", flow, "earnings"], ["Allowances", flow, "allowances"], ["Bonus", flow, "bonus"],
                ["Pension", flow, "pension"], ["Spouse / Social Security (net)", flow, "other_income"], ["Taxes", flow, "tax"],
                ["Living costs", flow, "spending"], ["Healthcare", flow, "health"], ["Debt paid", flow, "debt_payment"],
                ["Employee retirement savings", flow, "employee"], ["Employer savings", flow, "employer"],
                ["Brokerage target", flow, "brokerage_target"], ["Brokerage contributed", flow, "brokerage_contribution"],
                ["Brokerage target not funded", flow, "brokerage_unfunded"], ["Cash flow after contributions", flow, "surplus"],
                ["Brokerage withdrawals", flow, "brokerage_withdrawal"],
                ["Retirement withdrawals (gross)", flow, "withdrawals"], ["Unfunded expenses", flow, "shortfall"],
                ["Accessible assets (cash + brokerage)", balance, "liquid"], ["Cash / unallocated", balance, "cash"],
                ["Taxable brokerage", balance, "brokerage"], ["Traditional", balance, "traditional"], ["Roth", balance, "roth"],
                ["Property equity", balance, "equity"], ["Other debt", balance, "debt"], ["Net worth", balance, "net_worth"],
            ];
            const thead = node("thead"), tr = node("tr");
            tr.append(node("th", frequency === "months" ? "Month" : "Period"));
            columns.forEach(([title]) => { const th = node("th", title); th.scope = "col"; tr.append(th); });
            thead.append(tr); table.append(thead);
            const tbody = node("tbody");
            rows.forEach(row => {
                const line = node("tr"); line.append(node("td", row.label));
                columns.forEach(([, group, key]) => line.append(node("td", group ? dollars(row[group][key]) : key === "grade" ? row.grade : row.age.toFixed(1))));
                tbody.append(line);
            });
            table.append(tbody); wrapper.append(table); details.append(wrapper); $("tables").append(details);
        });
        wealthChart = chart(wealthChart, "wealth-chart", wealth, labels);
        brokerageChart = chart(brokerageChart, "brokerage-chart", brokerage, labels);
        payChart = chart(payChart, "pay-chart", basicPay, labels);
        cashFlow.length && (flowChart = chart(flowChart, "flow-chart", cashFlow, labels));
    }
    $("real").addEventListener("change", renderResults);
    $("frequency").addEventListener("change", () => {
        if (wantsMonthly() && result && !hasMonths(result)) {
            invalidate();
            $("status").textContent = "Loading monthly details…";
            calculate();
        } else {
            renderResults();
        }
    });
    $("add").addEventListener("click", () => {
        if (state.scenarios.length >= 4) return;
        const scenario = clone(state.scenarios.at(-1));
        scenario.name = `Alternative ${state.scenarios.length + 1}`;
        state.scenarios.push(scenario); scenarioForm(); changed();
    });
    async function listSaved() {
        const saved = await request("/saved");
        $("saved").replaceChildren(new Option("Choose a saved comparison", ""));
        savedNames = saved.map(item => item.name);
        saved.forEach(item => $("saved").append(new Option(`${item.name} · ${item.as_of}`, item.id)));
        if (savedId) $("saved").value = savedId;
    }
    async function save(copy) {
        if (saving || !isValid()) return;
        saving = true;
        $("save").disabled = $("save-copy").disabled = true;
        $("load").disabled = $("example").disabled = true;
        const payload = clone(state), current = revision, id = copy || !savedId ? crypto.randomUUID() : savedId;
        // A copy gets its own name, so the saved list can tell them apart. Only
        // the copy: a failed save must not leave the original renamed.
        const copyName = copy && savedId ? window.MilitaryHelpers.copyName(state.name, savedNames) : null;
        if (copyName) payload.name = copyName;
        try {
            await request(`/saved/${id}`, {method: "PUT", body: JSON.stringify(payload)});
            savedId = id;
            if (copyName) { state.name = copyName; $("name").value = copyName; }
            if (current === revision) dirty = false;
            $("save-status").textContent = current === revision ? "Saved" : "Earlier inputs saved; new edits are unsaved";
            await listSaved();
        } catch (error) { errors(error); $("save-status").textContent = "Could not complete save"; }
        finally { saving = false; $("save").disabled = $("save-copy").disabled = false; $("load").disabled = $("example").disabled = false; }
    }
    $("save").addEventListener("click", () => save(false));
    $("save-copy").addEventListener("click", () => save(true));
    function rebuild() {
        // Loading a v1 comparison must not silently opt into different pay rules.
        state.military.pay_mode ??= "manual";
        state.profile.pay_service_years ??= null;
        state.pay_table_year ??= config.payTable.year;
        state.baseline.brokerage ??= 0;
        state.assumptions.brokerage_return ??= 6;
        state.scenarios.forEach(s => { s.promotions ??= []; s.military_brokerage_pct ??= 0; s.civilian_brokerage_pct ??= 0; });
        $("name").value = state.name; sharedForm(); scenarioForm(); invalidate();
        $("baseline-label").textContent = `Starting values as of ${state.as_of}. Review the editable balances below.`;
        calculate();
    }
    $("load").addEventListener("click", async () => {
        const id = $("saved").value;
        if (!id || (dirty && !window.confirm("Replace unsaved inputs with this saved comparison?"))) return;
        const current = revision;
        try {
            const loaded = await request(`/saved/${id}`);
            if (current !== revision) { $("save-status").textContent = "Inputs changed while loading. Select Load again to replace them."; return; }
            state = loaded; savedId = id; dirty = false;
            $("save-status").textContent = "Loaded saved inputs and frozen balances"; rebuild();
        } catch (error) { errors(error); }
    });
    function accountDates(baseline) {
        $("account-dates").replaceChildren();
        baseline.accounts.forEach(account => $("account-dates").append(node("li", `${account.name}: ${account.date || "no balance snapshot"}${account.manual ? " (manual; review holdings)" : ""}`)));
        if (!baseline.accounts.length) $("account-dates").append(node("li", "No active accounts. Enter your starting finances manually."));
    }
    $("refresh").addEventListener("click", async () => {
        $("refresh").disabled = true;
        try {
            const latest = await request("/baseline");
            const review = $("refresh-review"); review.hidden = false; review.replaceChildren();
            review.append(node("p", `Latest account values (${latest.as_of})`, "text-sm font-semibold"));
            Object.entries(latest.values).forEach(([key, value]) => {
                const label = node("label", undefined, "flex gap-2 items-center text-sm mt-2");
                const check = node("input"); check.type = "checkbox"; check.dataset.refreshKey = key;
                const title = window.MilitaryHelpers.baselineLabel(key);
                label.append(check, node("span", `${title}: ${dollars(state.baseline[key])} → ${dollars(value)}`)); review.append(label);
            });
            const apply = node("button", "Apply selected balances", "btn btn-primary btn-sm mt-3"); apply.type = "button";
            apply.addEventListener("click", () => {
                const selected = Array.from(review.querySelectorAll("input:checked"));
                if (!selected.length) return;
                selected.forEach(check => { state.baseline[check.dataset.refreshKey] = latest.values[check.dataset.refreshKey]; });
                state.as_of = latest.as_of; review.hidden = true; accountDates(latest); sharedForm(); changed();
                $("baseline-label").textContent = `Selected balances refreshed ${latest.as_of}; remaining overrides preserved. Projection dates restart from this date.`;
            }); review.append(apply);
        } catch (error) { errors(error); }
        finally { $("refresh").disabled = false; }
    });
    $("example").addEventListener("click", () => {
        if (dirty && !window.confirm("Replace unsaved inputs with an illustrative example?")) return;
        state = clone(config.initial); savedId = null;
        state.name = "Example — illustrative inputs";
        Object.assign(state.profile, {branch: "Army", component: "Active duty", rank: "O-3", age: 30, service_years: 8, retirement_system: "BRS", filing_status: "Single"});
        Object.assign(state.baseline, {liquid: 50000, brokerage: 30000, retirement: 80000, equity: 0, debt: 0});
        Object.assign(state.military, {basic_pay: 6000, historical_basic_pay: 5500, bah: 2000, bas: 300});
        state.scenarios.forEach(s => Object.assign(s, {spending: 4000, civilian_spending: 4500, salary: 100000, military_brokerage_pct: 10, civilian_brokerage_pct: 10}));
        state.scenarios[0].exit_years = 12; state.scenarios[0].health_civilian = 250;
        state.scenarios[0].promotions = [{grade: "O-4", service_years: 10}, {grade: "O-5", service_years: 16}];
        state.scenarios[1].exit_years = 1;
        rebuild(); markDirty();
        $("baseline-label").textContent = "Illustrative example balances, not your accounts.";
    });
    window.addEventListener("beforeunload", event => { if (dirty) { event.preventDefault(); event.returnValue = ""; } });
    sharedForm(); scenarioForm(); accountDates(config.baseline);
    $("baseline-label").textContent = `Imported account totals as of ${state.as_of}. Review before using.`;
    listSaved().catch(error => { $("save-status").textContent = `Saved comparisons unavailable: ${error.message}`; });
})();
