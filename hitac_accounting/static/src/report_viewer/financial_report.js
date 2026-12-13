import { Component, onWillStart, useState, useSubEnv } from "@odoo/owl";
import { _t } from "@web/core/l10n/translation";
import { registry } from "@web/core/registry";
import { useService } from "@web/core/utils/hooks";
import { download } from "@web/core/network/download";
import { Dropdown } from "@web/core/dropdown/dropdown";
import { DropdownItem } from "@web/core/dropdown/dropdown_item";
import { useSetupAction } from "@web/search/action_hook";
import { Layout } from "@web/search/layout";
import { getDefaultConfig } from "@web/views/view";

const MODEL = "hitac.financial.report";

/**
 * Interactive financial report (Balance Sheet, P&L, ledgers, aged balances...).
 * The whole content is computed server side by `hitac.financial.report`;
 * this component only handles filters, folding, drill-down and exports.
 */
export class HitacFinancialReport extends Component {
    static template = "hitac_accounting.FinancialReport";
    static components = { Layout, Dropdown, DropdownItem };
    static props = ["*"];

    setup() {
        useSubEnv({ config: { ...getDefaultConfig(), ...this.env.config } });
        useSetupAction({
            getLocalState: () => ({ hitacReportOptions: this.state.options }),
        });
        this.orm = useService("orm");
        this.action = useService("action");
        this.ui = useService("ui");
        this.notification = useService("notification");

        const params = this.props.action.params || {};
        this.reportKey = params.report_key;
        this.state = useState({
            info: null,
            options: (this.props.state && this.props.state.hitacReportOptions) || params.options || null,
            data: null,
            lines: [],
            unfolded: new Set(),
            loading: false,
            loadingLines: new Set(),
            journalFilter: "",
        });
        onWillStart(async () => {
            this.state.info = await this.orm.call(MODEL, "get_report_info", [this.reportKey]);
            await this.load();
        });
    }

    // ------------------------------------------------------------------
    // Data
    // ------------------------------------------------------------------

    async load() {
        this.state.loading = true;
        try {
            const data = await this.orm.call(MODEL, "get_report_data", [this.reportKey, this.state.options]);
            this.state.data = data;
            this.state.options = data.options;
            this.state.lines = data.lines;
            const unfolded = new Set();
            for (const line of data.lines) {
                if (data.options.unfold_all || (!line.lazy && ["section", "group"].includes(line.class))) {
                    unfolded.add(line.id);
                }
            }
            this.state.unfolded = unfolded;
            if (data.options.unfold_all) {
                await this.expandAllLazy();
            }
        } finally {
            this.state.loading = false;
        }
    }

    async expandAllLazy() {
        const lazyLines = this.state.lines.filter((l) => l.lazy && !l.loaded);
        for (const line of lazyLines) {
            await this.loadChildren(line);
            this.state.unfolded.add(line.id);
        }
    }

    async loadChildren(line) {
        this.state.loadingLines.add(line.id);
        try {
            const children = await this.orm.call(MODEL, "get_expanded_lines", [
                this.reportKey,
                this.state.options,
                line.id,
            ]);
            const index = this.state.lines.findIndex((l) => l.id === line.id);
            const target = this.state.lines[index];
            target.loaded = true;
            this.state.lines.splice(index + 1, 0, ...children);
        } finally {
            this.state.loadingLines.delete(line.id);
        }
    }

    async setOption(path, value) {
        const options = JSON.parse(JSON.stringify(this.state.options));
        let target = options;
        const keys = path.split(".");
        for (const key of keys.slice(0, -1)) {
            target = target[key];
        }
        target[keys.at(-1)] = value;
        this.state.options = options;
        await this.load();
    }

    // ------------------------------------------------------------------
    // Getters
    // ------------------------------------------------------------------

    get title() {
        return (this.state.info && this.state.info.name) || "";
    }

    get visibleLines() {
        const byId = new Map(this.state.lines.map((l) => [l.id, l]));
        return this.state.lines.filter((line) => {
            let parentId = line.parent_id;
            while (parentId) {
                if (!this.state.unfolded.has(parentId)) {
                    return false;
                }
                parentId = byId.get(parentId)?.parent_id;
            }
            return true;
        });
    }

    get dateFilterName() {
        const options = this.state.options;
        if (!options || !this.state.info) {
            return "";
        }
        if (options.date.filter === "custom") {
            return this.state.data ? this.state.data.options.periods[0].name : "";
        }
        const filter = this.state.info.date_filters.find((f) => f.key === options.date.filter);
        return filter ? filter.name : "";
    }

    get comparisonName() {
        const filter = this.state.options?.comparison?.filter;
        return {
            no_comparison: _t("No Comparison"),
            previous_period: _t("Previous Period"),
            same_last_year: _t("Same Period Last Year"),
        }[filter];
    }

    get journalsName() {
        const options = this.state.options;
        if (!options || !options.journal_ids.length) {
            return _t("All Journals");
        }
        return options.available_journals
            .filter((j) => options.journal_ids.includes(j.id))
            .map((j) => j.code)
            .join(", ");
    }

    get filteredJournals() {
        const search = this.state.journalFilter.toLowerCase();
        return this.state.options.available_journals.filter(
            (j) => !search || j.name.toLowerCase().includes(search)
        );
    }

    get accountTypeName() {
        return {
            receivable: _t("Receivable"),
            payable: _t("Payable"),
            both: _t("Receivable and Payable"),
        }[this.state.options.account_type];
    }

    lineClass(line) {
        const classes = [`o_hitac_level_${Math.min(line.level, 4)}`];
        if (line.class) {
            classes.push(...line.class.split(" ").map((c) => `o_hitac_line_${c}`));
        }
        if (line.unfoldable) {
            classes.push("o_hitac_unfoldable");
        }
        return classes.join(" ");
    }

    isUnfolded(line) {
        return this.state.unfolded.has(line.id);
    }

    // ------------------------------------------------------------------
    // Handlers
    // ------------------------------------------------------------------

    async onToggleLine(line) {
        if (!line.unfoldable) {
            if (line.clickable) {
                await this.openLine(line);
            }
            return;
        }
        if (this.state.unfolded.has(line.id)) {
            this.state.unfolded.delete(line.id);
            return;
        }
        if (line.lazy && !line.loaded) {
            await this.loadChildren(line);
        }
        this.state.unfolded.add(line.id);
    }

    async openLine(line, columnIndex = null) {
        if (!line.clickable) {
            return;
        }
        const action = await this.orm.call(MODEL, "action_open_line", [
            this.reportKey,
            this.state.options,
            line.id,
            columnIndex,
        ]);
        if (action) {
            await this.action.doAction(action);
        }
    }

    onDateFilter(key) {
        this.setOption("date.filter", key);
    }

    onCustomDate(field, ev) {
        const value = ev.target.value;
        if (!value) {
            return;
        }
        const options = JSON.parse(JSON.stringify(this.state.options));
        options.date.filter = "custom";
        options.date[field] = value;
        this.state.options = options;
        this.load();
    }

    onComparison(filter) {
        this.setOption("comparison.filter", filter);
    }

    onComparisonNumber(ev) {
        const value = parseInt(ev.target.value, 10) || 1;
        this.setOption("comparison.number_period", value);
    }

    onToggleJournal(journalId) {
        const ids = new Set(this.state.options.journal_ids);
        if (ids.has(journalId)) {
            ids.delete(journalId);
        } else {
            ids.add(journalId);
        }
        this.setOption("journal_ids", [...ids]);
    }

    onToggleOption(name) {
        this.setOption(name, !this.state.options[name]);
    }

    onAccountType(value) {
        this.setOption("account_type", value);
    }

    async onUnfoldAll() {
        const unfold = !this.state.options.unfold_all;
        this.state.options.unfold_all = unfold;
        if (unfold) {
            for (const line of this.state.lines) {
                if (line.unfoldable) {
                    this.state.unfolded.add(line.id);
                }
            }
            await this.expandAllLazy();
        } else {
            this.state.unfolded = new Set(
                this.state.lines
                    .filter((l) => !l.lazy && ["section", "group"].includes(l.class))
                    .map((l) => l.id)
            );
        }
    }

    async onPrintPdf() {
        await this.action.doAction({
            type: "ir.actions.report",
            report_type: "qweb-pdf",
            report_name: "hitac_accounting.report_financial",
            report_file: "hitac_accounting.report_financial",
            data: { report_key: this.reportKey, options: this.state.options },
            display_name: this.title,
        });
    }

    async onExportXlsx() {
        this.ui.block();
        try {
            await download({
                url: "/hitac_accounting/export_xlsx",
                data: {
                    report_key: this.reportKey,
                    options: JSON.stringify(this.state.options),
                },
            });
        } finally {
            this.ui.unblock();
        }
    }
}

registry.category("actions").add("hitac_accounting.financial_report", HitacFinancialReport);
