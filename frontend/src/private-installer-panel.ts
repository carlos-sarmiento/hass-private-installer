import { LitElement, css, html, nothing, type PropertyValues } from "lit";
import { customElement, property, state } from "lit/decorators.js";

import type {
  AdoptionResult,
  Channel,
  HomeAssistant,
  InstallerState,
  OperationResult,
  PackageState,
  PackageType,
  ProgressEvent,
} from "./types";

const EMPTY_STATE: InstallerState = { domains: [], packages: [], restart_required: false };
const INSTALL_FEEDBACK = "install";
const INVENTORY_FEEDBACK = "inventory";
const ADOPT_FEEDBACK = "adopt";

interface OperationFeedback {
  message: string;
  tone: "progress" | "success" | "error";
  timestamp?: string;
  progress?: number;
}

@customElement("private-installer-panel")
export class PrivateInstallerPanel extends LitElement {
  @property({ attribute: false }) public hass?: HomeAssistant;
  @state() private installerState: InstallerState = EMPTY_STATE;
  @state() private loading = true;
  @state() private error = "";
  @state() private query = "";
  @state() private typeFilter = "all";
  @state() private statusFilter = "all";
  @state() private repositoryUrl = "";
  @state() private repositoryPath = "";
  @state() private packageType: PackageType = "integration";
  @state() private channel: Channel = "release";
  @state() private pendingKey?: string;
  @state() private removalCandidate?: PackageState;
  @state() private channelSelections: Record<string, Channel> = {};
  @state() private operationFeedback: Record<string, OperationFeedback> = {};
  @state() private installResult?: OperationResult;
  @state() private adoptRepositoryUrl = "";
  @state() private adoptRepositoryPath = "";
  @state() private adoptChannel: Channel = "release";
  @state() private adoptDomain = "";
  @state() private adoptConfirmed = false;
  @state() private adoptResult?: AdoptionResult;
  private unsubscribeProgress?: () => void;
  private removalTrigger?: HTMLElement;
  private initializing = false;

  public disconnectedCallback(): void {
    super.disconnectedCallback();
    this.unsubscribeProgress?.();
    this.unsubscribeProgress = undefined;
  }

  protected firstUpdated(): void {
    void this.initialize();
  }

  protected updated(changed: PropertyValues<this>): void {
    if (changed.has("hass") && this.hass && this.loading) void this.initialize();
  }

  private async initialize(): Promise<void> {
    if (!this.hass || this.initializing) return;
    this.initializing = true;
    try {
      await this.loadState();
      if (!this.unsubscribeProgress) {
        this.unsubscribeProgress = await this.hass.connection.subscribeMessage<ProgressEvent>(
          (event) => {
            const key =
              (this.pendingKey === INSTALL_FEEDBACK && event.operation === "install") ||
              (this.pendingKey === ADOPT_FEEDBACK && event.operation === "adopt")
                ? this.pendingKey
                : event.package_id || INVENTORY_FEEDBACK;
            this.setFeedback(key, {
              message: event.message,
              tone: event.phase === "failed" ? "error" : event.phase === "complete" ? "success" : "progress",
              timestamp: ["complete", "failed"].includes(event.phase) ? new Date().toISOString() : undefined,
              progress: event.progress,
            });
            if (["complete", "failed"].includes(event.phase)) void this.loadState();
          },
          { type: "private_installer/subscribe" },
        );
      }
    } catch (error) {
      this.error = this.message(error);
    } finally {
      this.initializing = false;
    }
  }

  private async loadState(): Promise<void> {
    if (!this.hass) return;
    try {
      this.installerState = await this.hass.callWS<InstallerState>({ type: "private_installer/state" });
      this.error = "";
    } catch (error) {
      this.error = this.message(error);
    } finally {
      this.loading = false;
    }
  }

  private get filteredPackages(): PackageState[] {
    const needle = this.query.trim().toLocaleLowerCase();
    return this.installerState.packages.filter((item) => {
      const matchesQuery = !needle || [item.display_name, item.repository_url, item.package_id].some((value) => value.toLocaleLowerCase().includes(needle));
      const matchesType = this.typeFilter === "all" || item.package_type === this.typeFilter;
      const matchesStatus = this.statusFilter === "all" ||
        (this.statusFilter === "updates" && item.update_available) ||
        (this.statusFilter === "attention" && (!item.available || item.restart_required || Boolean(item.last_error)));
      return matchesQuery && matchesType && matchesStatus;
    });
  }

  private setFeedback(key: string, feedback: OperationFeedback): void {
    this.operationFeedback = { ...this.operationFeedback, [key]: feedback };
  }

  private isOperationResult(value: unknown): value is OperationResult {
    return Boolean(value && typeof value === "object" && "package_id" in value && "changed" in value && "restart_required" in value && "resource_url" in value);
  }

  private isRefreshResult(value: unknown): value is { refreshed: unknown[]; failed: unknown[] } {
    return Boolean(value && typeof value === "object" && "refreshed" in value && Array.isArray(value.refreshed) && "failed" in value && Array.isArray(value.failed));
  }

  private async run<T>(command: Record<string, unknown>, key: string, label: string): Promise<T | undefined> {
    if (!this.hass || this.pendingKey) return undefined;
    this.pendingKey = key;
    this.setFeedback(key, { message: `${label}…`, tone: "progress", progress: 0 });
    try {
      const result = await this.hass.callWS<T>(command);
      await this.loadState();
      let message = `${label} completed.`;
      if (this.isOperationResult(result) && !result.changed) {
        message = `${label} completed; no changes were needed.`;
      } else if (this.isRefreshResult(result)) {
        message = result.failed.length
          ? `${label} completed with ${result.failed.length} failure${result.failed.length === 1 ? "" : "s"}.`
          : `${label} completed for ${result.refreshed.length} package${result.refreshed.length === 1 ? "" : "s"}.`;
      }
      this.setFeedback(key, { message, tone: "success", timestamp: new Date().toISOString(), progress: 100 });
      return result;
    } catch (error) {
      this.setFeedback(key, { message: this.message(error), tone: "error", timestamp: new Date().toISOString() });
      return undefined;
    } finally {
      this.pendingKey = undefined;
    }
  }

  private async install(event: SubmitEvent): Promise<void> {
    event.preventDefault();
    this.installResult = undefined;
    const result = await this.run<OperationResult>({
      type: "private_installer/install",
      repository_url: this.repositoryUrl.trim(),
      package_type: this.packageType,
      channel: this.channel,
      repository_path: this.repositoryPath.trim(),
    }, INSTALL_FEEDBACK, "Install");
    if (this.isOperationResult(result)) {
      this.installResult = result;
      this.repositoryUrl = "";
      this.repositoryPath = "";
    }
  }

  private get adoptionReady(): boolean {
    return Boolean(this.adoptRepositoryUrl.trim() && this.adoptDomain.trim() && this.adoptConfirmed);
  }

  private resetAdoptionForm(): void {
    this.adoptRepositoryUrl = "";
    this.adoptRepositoryPath = "";
    this.adoptChannel = "release";
    this.adoptDomain = "";
    this.adoptConfirmed = false;
  }

  private async adopt(event: SubmitEvent): Promise<void> {
    event.preventDefault();
    if (!this.adoptionReady || this.pendingKey) return;
    this.adoptResult = undefined;
    const result = await this.run<AdoptionResult>({
      type: "private_installer/adopt",
      repository_url: this.adoptRepositoryUrl.trim(),
      package_type: "integration",
      channel: this.adoptChannel,
      repository_path: this.adoptRepositoryPath.trim(),
      expected_domain: this.adoptDomain.trim(),
      confirm: true,
    }, ADOPT_FEEDBACK, "Adoption");
    if (result && result.operation === "adopt") {
      this.adoptResult = result;
      this.resetAdoptionForm();
    }
  }

  private navigateToSettings(): void {
    this.navigate("/config/integrations/integration/private_installer");
  }

  private navigate(path: string): void {
    history.pushState(null, "", path);
    window.dispatchEvent(new Event("location-changed"));
  }

  private message(value: unknown): string {
    if (value instanceof Error) return value.message;
    if (typeof value === "object" && value && "message" in value) return String(value.message);
    return String(value);
  }

  private formatDate(value: string): string {
    const date = new Date(value);
    if (Number.isNaN(date.valueOf())) return value;
    return new Intl.DateTimeFormat(this.hass?.language ?? "en", { dateStyle: "medium", timeStyle: "short" }).format(date);
  }

  private async copyText(value: string, label: string, key: string): Promise<void> {
    try {
      if (!navigator.clipboard) throw new Error("Clipboard access is unavailable in this browser.");
      await navigator.clipboard.writeText(value);
      this.setFeedback(key, { message: `${label} copied to clipboard.`, tone: "success", timestamp: new Date().toISOString() });
    } catch (error) {
      this.setFeedback(key, { message: this.message(error), tone: "error" });
    }
  }

  protected render() {
    if (this.loading) return html`<main class="page loading" aria-busy="true"><ha-circular-progress active></ha-circular-progress><p>Loading Private Installer…</p></main>`;
    const updates = this.installerState.packages.filter((item) => item.update_available).length;
    return html`
      <main class="page">
        <header class="page-header">
          <div><h1>Private Installer</h1><p>Install and manage trusted private integrations and frontend plugins.</p></div>
          <div class="summary" aria-label="Package summary"><span><strong>${this.installerState.packages.length}</strong> managed</span><span><strong>${updates}</strong> update${updates === 1 ? "" : "s"}</span></div>
        </header>

        ${this.installerState.restart_required ? html`
          <aside class="notice warning" role="status"><ha-icon icon="mdi:restart" aria-hidden="true"></ha-icon><div><strong>Restart required</strong><span>Integration files changed. Complete the Home Assistant restart repair to activate them.</span></div><button class="text-button" @click=${() => this.navigate("/config/repairs")}>Open repairs</button></aside>
        ` : nothing}
        ${this.error ? html`
          <aside class="notice error" role="alert"><ha-icon icon="mdi:alert-circle-outline" aria-hidden="true"></ha-icon><div><strong>Could not load installer state</strong><span>${this.error}</span></div><button class="icon-button" aria-label="Dismiss error" @click=${() => (this.error = "")}><ha-icon icon="mdi:close" aria-hidden="true"></ha-icon></button></aside>
        ` : nothing}

        <ha-card class="section-card install-card">
          <div class="card-header"><h2>Install package</h2><p>Add a package from a repository covered by a configured credential.</p></div>
          <form @submit=${this.install} aria-label="Install package">
            <label class="repository-field"><span>Repository URL</span><input required type="url" autocomplete="url" placeholder="https://forge.example/owner/repository" .value=${this.repositoryUrl} @input=${(event: InputEvent) => (this.repositoryUrl = (event.target as HTMLInputElement).value)} /></label>
            <label><span>Package type</span><select .value=${this.packageType} @change=${(event: Event) => (this.packageType = (event.target as HTMLSelectElement).value as PackageType)}><option value="integration">Integration</option><option value="plugin">Frontend plugin</option></select></label>
            <label><span>Channel</span><select .value=${this.channel} @change=${(event: Event) => (this.channel = (event.target as HTMLSelectElement).value as Channel)}><option value="release">Latest release</option><option value="main">main</option><option value="master">master</option></select></label>
            <label><span>Repository subpath <small>Optional</small></span><input placeholder="packages/my-card" .value=${this.repositoryPath} @input=${(event: InputEvent) => (this.repositoryPath = (event.target as HTMLInputElement).value)} /></label>
            <div class="form-actions"><button class="primary-button" type="submit" ?disabled=${Boolean(this.pendingKey)} aria-busy=${this.pendingKey === INSTALL_FEEDBACK ? "true" : "false"}>${this.pendingKey === INSTALL_FEEDBACK ? "Installing…" : "Install"}</button></div>
          </form>
          ${this.renderFeedback(INSTALL_FEEDBACK)}
          ${this.installResult ? this.renderInstallResult(this.installResult) : nothing}
        </ha-card>
        ${this.renderAdoptionCard()}

        <section class="domains" aria-labelledby="domains-title">
          <div class="section-heading"><div><h2 id="domains-title">Credential domains</h2><p>Repository access used by managed packages.</p></div><button class="text-button" @click=${this.navigateToSettings}>Manage credentials</button></div>
          <div class="domain-grid">
            ${this.installerState.domains.length ? this.installerState.domains.map((domain) => {
              const healthy = domain.status === "ready" || domain.status === "healthy";
              return html`<ha-card class="domain-card ${healthy ? "" : "domain-unhealthy"}">
                <div class="domain-main"><ha-icon icon=${healthy ? "mdi:check-circle-outline" : "mdi:alert-circle-outline"} aria-hidden="true"></ha-icon><div><strong>${domain.base_url}</strong><span>${domain.provider === "github" ? "GitHub" : "Forgejo"}</span></div></div>
                <div class="domain-meta"><span class="status-chip ${healthy ? "success" : "attention"}">${healthy ? "Ready" : "Needs attention"}</span><span>${domain.installed_count} package${domain.installed_count === 1 ? "" : "s"}</span></div>
                ${healthy ? nothing : html`<button class="text-button domain-action" @click=${this.navigateToSettings}>Review credential</button>`}
              </ha-card>`;
            }) : html`<ha-card class="domain-empty"><p>No credential domains configured.</p><button class="text-button" @click=${this.navigateToSettings}>Add credential</button></ha-card>`}
          </div>
        </section>

        <section class="inventory" aria-labelledby="inventory-title">
          <div class="section-heading inventory-heading"><div><h2 id="inventory-title">Managed packages</h2><p>Check for updates, change channels, or remove managed files.</p></div><button class="secondary-button" ?disabled=${Boolean(this.pendingKey)} aria-busy=${this.pendingKey === INVENTORY_FEEDBACK ? "true" : "false"} @click=${() => this.run({ type: "private_installer/refresh" }, INVENTORY_FEEDBACK, "Update check")}><ha-icon icon="mdi:refresh" aria-hidden="true"></ha-icon>Check all</button></div>
          ${this.renderFeedback(INVENTORY_FEEDBACK)}
          <div class="filters" aria-label="Package filters">
            <label class="search-field"><span class="visually-hidden">Search packages</span><ha-icon icon="mdi:magnify" aria-hidden="true"></ha-icon><input aria-label="Search packages" placeholder="Search name, repository, or package ID" .value=${this.query} @input=${(event: InputEvent) => (this.query = (event.target as HTMLInputElement).value)} /></label>
            <label><span class="visually-hidden">Filter package type</span><select aria-label="Filter package type" .value=${this.typeFilter} @change=${(event: Event) => (this.typeFilter = (event.target as HTMLSelectElement).value)}><option value="all">All types</option><option value="integration">Integrations</option><option value="plugin">Plugins</option></select></label>
            <label><span class="visually-hidden">Filter package status</span><select aria-label="Filter package status" .value=${this.statusFilter} @change=${(event: Event) => (this.statusFilter = (event.target as HTMLSelectElement).value)}><option value="all">Every status</option><option value="updates">Updates ready</option><option value="attention">Needs attention</option></select></label>
          </div>
          ${this.filteredPackages.length ? html`<div class="package-list">${this.filteredPackages.map((item) => this.renderPackage(item))}</div>` : html`<ha-card class="empty-state"><ha-icon icon="mdi:package-variant" aria-hidden="true"></ha-icon><h3>No packages found</h3><p>Install a repository above or adjust the current filters.</p></ha-card>`}
        </section>
        ${this.removalCandidate ? this.renderRemovalDialog(this.removalCandidate) : nothing}
      </main>`;
  }

  private renderInstallResult(result: OperationResult) {
    return html`<div class="install-result" aria-label="Installed package details"><strong>${result.changed ? "Package installed" : "Package already managed"}</strong>${this.renderCopyValue("Package ID", result.package_id, INSTALL_FEEDBACK)}${result.resource_url ? html`${this.renderCopyValue("Frontend resource URL", result.resource_url, INSTALL_FEEDBACK)}<p class="help-text">Lovelace YAML mode: copy this URL into your dashboard resource configuration as a JavaScript module.</p>` : nothing}</div>`;
  }

  private renderAdoptionCard() {
    return html`<ha-card class="section-card adopt-card">
      <div class="card-header"><h2>Adopt integration</h2><p>One-time administrator migration of an existing, unmanaged integration directory into Private Installer.</p></div>
      <div class="adoption-warning" role="alert">
        <ha-icon icon="mdi:archive-alert-outline" aria-hidden="true"></ha-icon>
        <ul>
          <li>The original tree is archived permanently at the returned archive path, which is retained indefinitely. There is no restore endpoint, so take a full configuration backup first.</li>
          <li>Only repository code and the HACS-declared <code>persistent_directory</code> are active afterwards. Undeclared local files remain in the archive and are not merged into the new code.</li>
          <li>Config entries and other integrations' storage are unchanged.</li>
          <li>A Home Assistant restart is required before the adopted integration runs.</li>
        </ul>
      </div>
      <form @submit=${this.adopt} aria-label="Adopt integration">
        <label class="repository-field"><span>Repository URL</span><input required type="url" autocomplete="url" placeholder="https://forge.example/owner/repository" .value=${this.adoptRepositoryUrl} @input=${(event: InputEvent) => (this.adoptRepositoryUrl = (event.target as HTMLInputElement).value)} /></label>
        <label><span>Channel</span><select .value=${this.adoptChannel} @change=${(event: Event) => (this.adoptChannel = (event.target as HTMLSelectElement).value as Channel)}><option value="release">Latest release</option><option value="main">main</option><option value="master">master</option></select></label>
        <label><span>Existing domain</span><input required pattern="[a-z0-9_]+" placeholder="my_integration" .value=${this.adoptDomain} @input=${(event: InputEvent) => (this.adoptDomain = (event.target as HTMLInputElement).value)} /></label>
        <label><span>Repository subpath <small>Optional</small></span><input placeholder="packages/my-card" .value=${this.adoptRepositoryPath} @input=${(event: InputEvent) => (this.adoptRepositoryPath = (event.target as HTMLInputElement).value)} /></label>
        <label class="confirm-field"><input type="checkbox" .checked=${this.adoptConfirmed} @change=${(event: Event) => (this.adoptConfirmed = (event.target as HTMLInputElement).checked)} /><span>I have taken a full configuration backup and understand the original tree is archived permanently.</span></label>
        <div class="form-actions"><button class="primary-button" type="submit" ?disabled=${!this.adoptionReady || Boolean(this.pendingKey)} aria-busy=${this.pendingKey === ADOPT_FEEDBACK ? "true" : "false"}>${this.pendingKey === ADOPT_FEEDBACK ? "Adopting…" : "Adopt integration"}</button></div>
      </form>
      ${this.renderFeedback(ADOPT_FEEDBACK)}
      ${this.adoptResult ? this.renderAdoptionResult(this.adoptResult) : nothing}
    </ha-card>`;
  }

  private renderAdoptionResult(result: AdoptionResult) {
    return html`<div class="install-result adopt-result" aria-label="Adoption result">
      <strong>Integration adopted</strong>
      ${this.renderCopyValue("Operation ID", result.operation_id, ADOPT_FEEDBACK)}
      ${this.renderCopyValue("Package ID", result.package_id, ADOPT_FEEDBACK)}
      ${this.renderCopyValue("Installed version", result.installed_version ?? "unknown", ADOPT_FEEDBACK)}
      ${result.installed_sha ? this.renderCopyValue("Installed SHA", result.installed_sha, ADOPT_FEEDBACK) : nothing}
      ${result.payload_sha256 ? this.renderCopyValue("Payload SHA-256", result.payload_sha256, ADOPT_FEEDBACK) : nothing}
      ${result.adoption_archive ? html`${this.renderCopyValue("Adoption archive", result.adoption_archive, ADOPT_FEEDBACK)}<p class="help-text">Relative to the Home Assistant configuration directory and retained indefinitely. Review the archive before deleting it.</p>` : nothing}
      ${result.restart_required ? html`<p class="help-text">Restart Home Assistant to activate the adopted integration.</p>` : nothing}
    </div>`;
  }

  private renderCopyValue(label: string, value: string, feedbackKey: string) {
    return html`<div class="copy-row"><div><span>${label}</span><code>${value}</code></div><button class="icon-button" aria-label=${`Copy ${label.toLocaleLowerCase()}`} title=${`Copy ${label.toLocaleLowerCase()}`} @click=${() => this.copyText(value, label, feedbackKey)}><ha-icon icon="mdi:content-copy" aria-hidden="true"></ha-icon></button></div>`;
  }

  private renderFeedback(key: string) {
    const feedback = this.operationFeedback[key];
    if (!feedback) return nothing;
    return html`<div class="operation-feedback ${feedback.tone}" role=${feedback.tone === "error" ? "alert" : "status"} aria-live=${feedback.tone === "error" ? "assertive" : "polite"}>
      <ha-icon icon=${feedback.tone === "error" ? "mdi:alert-circle-outline" : feedback.tone === "success" ? "mdi:check-circle-outline" : "mdi:progress-clock"} aria-hidden="true"></ha-icon>
      <div><span>${feedback.message}</span>${feedback.timestamp ? html`<time datetime=${feedback.timestamp}>${this.formatDate(feedback.timestamp)}</time>` : nothing}${feedback.tone === "progress" && feedback.progress !== undefined ? html`<progress max="100" .value=${feedback.progress} aria-label="Operation progress">${feedback.progress}%</progress>` : nothing}</div>
    </div>`;
  }

  private renderPackage(item: PackageState) {
    const stateClass = !item.available ? "unavailable" : item.update_available ? "update" : item.restart_required ? "attention" : "current";
    const stateLabel = !item.available ? "Unavailable" : item.update_available ? "Update available" : item.restart_required ? "Restart required" : "Up to date";
    const selectedChannel = this.channelSelections[item.package_id] ?? item.channel;
    const pending = this.pendingKey === item.package_id;
    return html`<ha-card class="package-card" aria-label=${item.display_name}>
      <div class="package-header"><div class="package-identity"><ha-icon icon=${item.package_type === "integration" ? "mdi:puzzle-outline" : "mdi:view-dashboard-outline"} aria-hidden="true"></ha-icon><div><h3>${item.display_name}</h3><span>${item.package_type === "integration" ? "Integration" : "Frontend plugin"}</span></div></div><span class="status-chip ${stateClass}">${stateLabel}</span></div>
      <p class="repository">${item.repository_url}${item.repository_path ? ` / ${item.repository_path}` : ""}</p>
      <div class="package-details"><dl><div><dt>Installed</dt><dd>${item.installed_version}</dd></div><div><dt>Available</dt><dd>${item.latest_version}</dd></div><div><dt>Channel</dt><dd>${item.channel}</dd></div></dl><p class="last-checked"><ha-icon icon="mdi:clock-outline" aria-hidden="true"></ha-icon>Last checked ${item.last_checked ? html`<time datetime=${item.last_checked}>${this.formatDate(item.last_checked)}</time>` : "not yet"}</p></div>
      <div class="identifiers">${this.renderCopyValue("Package ID", item.package_id, item.package_id)}${item.resource_url ? html`${this.renderCopyValue("Frontend resource URL", item.resource_url, item.package_id)}<p class="help-text">For Lovelace YAML mode, add this URL as a JavaScript module resource.</p>` : nothing}</div>
      ${item.last_error ? html`<div class="package-error" role="alert"><ha-icon icon="mdi:alert-circle-outline" aria-hidden="true"></ha-icon><span>${item.last_error}</span></div>` : nothing}
      ${this.renderFeedback(item.package_id)}
      <div class="channel-control"><label><span>Update channel</span><select aria-label=${`Channel for ${item.display_name}`} .value=${selectedChannel} ?disabled=${pending || !item.available} @change=${(event: Event) => { this.channelSelections = { ...this.channelSelections, [item.package_id]: (event.target as HTMLSelectElement).value as Channel }; }}><option value="release">Latest release</option><option value="main">main</option><option value="master">master</option></select></label><button class="secondary-button" ?disabled=${Boolean(this.pendingKey) || !item.available || selectedChannel === item.channel} @click=${() => this.run({ type: "private_installer/change_channel", package_id: item.package_id, channel: selectedChannel }, item.package_id, "Channel change")}>Change channel</button></div>
      <div class="package-actions"><button class="primary-button" ?disabled=${Boolean(this.pendingKey) || !item.available || !item.update_available} aria-busy=${pending ? "true" : "false"} @click=${() => this.run({ type: "private_installer/update", package_id: item.package_id }, item.package_id, "Update")}>Update</button><button class="secondary-button" ?disabled=${Boolean(this.pendingKey)} @click=${() => this.run({ type: "private_installer/refresh", package_id: item.package_id }, item.package_id, "Update check")}>Check now</button><button class="danger-button" ?disabled=${Boolean(this.pendingKey) || !item.can_remove} title=${item.can_remove ? "Remove package" : "Private Installer cannot remove itself"} @click=${(event: Event) => this.openRemoval(item, event.currentTarget as HTMLElement)}>${item.can_remove ? "Remove" : "Protected"}</button></div>
    </ha-card>`;
  }

  private async openRemoval(item: PackageState, trigger: HTMLElement): Promise<void> {
    if (!item.can_remove) return;
    this.removalTrigger = trigger;
    this.removalCandidate = item;
    await this.updateComplete;
    this.shadowRoot?.querySelector<HTMLElement>(".dialog .cancel-button")?.focus();
  }

  private async closeRemoval(): Promise<void> {
    this.removalCandidate = undefined;
    await this.updateComplete;
    this.removalTrigger?.focus();
    this.removalTrigger = undefined;
  }

  private handleDialogKeydown(event: KeyboardEvent): void {
    if (event.key === "Escape") {
      event.preventDefault();
      void this.closeRemoval();
      return;
    }
    if (event.key !== "Tab") return;
    const dialog = event.currentTarget as HTMLElement;
    const focusable = [...dialog.querySelectorAll<HTMLElement>("button:not([disabled]), [href], input:not([disabled]), select:not([disabled]), [tabindex]:not([tabindex='-1'])")];
    if (!focusable.length) return;
    const first = focusable[0]!;
    const last = focusable[focusable.length - 1]!;
    if (event.shiftKey && (this.shadowRoot?.activeElement === first || this.shadowRoot?.activeElement === dialog)) {
      event.preventDefault();
      last.focus();
    } else if (!event.shiftKey && this.shadowRoot?.activeElement === last) {
      event.preventDefault();
      first.focus();
    }
  }

  private renderRemovalDialog(item: PackageState) {
    return html`<div class="dialog-backdrop" @click=${(event: MouseEvent) => { if (event.target === event.currentTarget) void this.closeRemoval(); }}><section class="dialog" role="dialog" aria-modal="true" aria-labelledby="remove-title" aria-describedby="remove-description" tabindex="-1" @keydown=${this.handleDialogKeydown}>
      <div class="dialog-title"><ha-icon icon="mdi:delete-alert-outline" aria-hidden="true"></ha-icon><h2 id="remove-title">Remove ${item.display_name}?</h2></div>
      <p id="remove-description">This permanently deletes every managed file for this package, including its declared persistent directory. Files Private Installer does not own are not touched.</p>
      ${item.configured ? html`<div class="configured-warning" role="alert"><strong>${item.config_entry_count} configured instance${item.config_entry_count === 1 ? "" : "s"} still ${item.config_entry_count === 1 ? "uses" : "use"} this integration.</strong><span>Resolve ${item.config_entry_count === 1 ? "it" : "them"} in integration settings before deleting the code.</span>${item.integration_domain ? html`<button class="text-button" @click=${async () => { await this.closeRemoval(); this.navigate(`/config/integrations/integration/${item.integration_domain}`); }}>Open integration settings</button>` : nothing}</div>` : nothing}
      <div class="dialog-actions"><button class="secondary-button cancel-button" @click=${this.closeRemoval}>Cancel</button><button class="danger-filled-button" @click=${async () => { await this.closeRemoval(); await this.run({ type: "private_installer/remove", package_id: item.package_id, confirm: true }, item.package_id, "Removal"); }}>I understand, remove permanently</button></div>
    </section></div>`;
  }

  static styles = css`
    :host{display:block;min-height:100%;color:var(--primary-text-color);background:var(--primary-background-color);font-family:var(--paper-font-body1_-_font-family,var(--mdc-typography-font-family,sans-serif));--border:var(--divider-color,rgba(127,127,127,.22));--muted:var(--secondary-text-color);--accent:var(--primary-color,#03a9f4);--error:var(--error-color,#db4437);--warning:var(--warning-color,#f57c00);--success:var(--success-color,#43a047)}
    *{box-sizing:border-box}button,input,select{font:inherit}button{cursor:pointer}button:disabled{cursor:default;opacity:var(--disabled-opacity,.38)}button:focus-visible,input:focus-visible,select:focus-visible,[tabindex]:focus-visible{outline:2px solid var(--accent);outline-offset:2px}.page{width:min(100%,1120px);min-height:100vh;margin:0 auto;padding:24px 24px 48px}.loading{display:grid;place-items:center;align-content:center;gap:16px;color:var(--muted)}
    .page-header,.section-heading{display:flex;align-items:flex-start;justify-content:space-between;gap:24px}.page-header{margin-bottom:24px}h1,h2,h3,p{margin-top:0}h1{margin-bottom:6px;font-size:24px;font-weight:500;line-height:32px}h2{margin-bottom:4px;font-size:20px;font-weight:500;line-height:28px}h3{margin-bottom:2px;font-size:18px;font-weight:500;line-height:24px}.page-header p,.section-heading p,.card-header p{margin-bottom:0;color:var(--muted);font-size:14px;line-height:20px}.summary{display:flex;gap:8px;flex-wrap:wrap}.summary span{padding:6px 10px;border-radius:16px;background:var(--secondary-background-color);color:var(--muted);font-size:13px;white-space:nowrap}.summary strong{color:var(--primary-text-color)}
    ha-card{display:block;color:var(--primary-text-color);background:var(--card-background-color);border-radius:var(--ha-card-border-radius,12px);box-shadow:var(--ha-card-box-shadow,0 2px 2px rgba(0,0,0,.12))}.section-card{margin-bottom:32px;padding:20px}.card-header{margin-bottom:20px}form{display:grid;grid-template-columns:minmax(240px,2fr) repeat(3,minmax(140px,1fr));gap:16px;align-items:end}label{display:grid;gap:7px;min-width:0;color:var(--muted);font-size:12px;font-weight:500}label small{font-weight:400}input,select{width:100%;min-height:40px;padding:8px 12px;border:1px solid var(--border);border-radius:4px;color:var(--primary-text-color);background:var(--card-background-color)}input::placeholder{color:var(--muted);opacity:.75}.form-actions{grid-column:1/-1;display:flex;justify-content:flex-end}
    .primary-button,.secondary-button,.danger-button,.danger-filled-button,.text-button,.icon-button{min-height:36px;border-radius:4px;font-weight:500}.primary-button{padding:0 18px;border:0;color:var(--text-primary-color,#fff);background:var(--accent)}.secondary-button,.danger-button{padding:0 14px;border:1px solid var(--border);color:var(--primary-text-color);background:transparent}.secondary-button{display:inline-flex;align-items:center;justify-content:center;gap:7px}.secondary-button ha-icon{--mdc-icon-size:18px}.danger-button{color:var(--error)}.danger-filled-button{padding:0 16px;border:0;color:#fff;background:var(--error)}.text-button{min-height:32px;padding:4px 8px;border:0;color:var(--accent);background:transparent}.icon-button{display:grid;place-items:center;width:36px;padding:0;border:0;color:var(--muted);background:transparent}.icon-button ha-icon{--mdc-icon-size:20px}
    .notice{display:flex;align-items:center;gap:14px;margin-bottom:20px;padding:14px 16px;border-left:4px solid;border-radius:4px;background:var(--card-background-color);box-shadow:var(--ha-card-box-shadow,0 1px 2px rgba(0,0,0,.12))}.notice.warning{border-color:var(--warning)}.notice.error{border-color:var(--error)}.notice>ha-icon{color:var(--warning)}.notice.error>ha-icon{color:var(--error)}.notice div{display:grid;flex:1;gap:3px}.notice span{color:var(--muted);font-size:14px;line-height:20px}.domains,.inventory{margin-top:32px}.section-heading{gap:16px;margin-bottom:16px}.domain-grid{display:grid;grid-template-columns:repeat(auto-fit,minmax(260px,1fr));gap:12px}.domain-card{padding:16px;border:1px solid transparent;box-shadow:none}.domain-unhealthy{border-color:var(--warning)}.domain-main{display:flex;align-items:center;gap:12px}.domain-main>ha-icon{color:var(--success)}.domain-unhealthy .domain-main>ha-icon{color:var(--warning)}.domain-main div{display:grid;min-width:0;gap:2px}.domain-main strong{overflow:hidden;text-overflow:ellipsis;font-size:14px}.domain-main span,.domain-meta{color:var(--muted);font-size:12px}.domain-meta{display:flex;align-items:center;justify-content:space-between;gap:8px;margin-top:14px}.domain-action{margin-top:8px;margin-left:-8px}.domain-empty{display:flex;align-items:center;justify-content:space-between;gap:12px;padding:16px;box-shadow:none}.domain-empty p{margin:0;color:var(--muted)}
    .inventory-heading{align-items:center}.filters{display:grid;grid-template-columns:minmax(220px,1fr) 180px 180px;gap:12px;margin-bottom:12px}.search-field{position:relative;display:block}.search-field ha-icon{position:absolute;top:10px;left:10px;color:var(--muted);--mdc-icon-size:20px}.search-field input{padding-left:38px}.package-list{display:grid;gap:12px}.package-card{padding:20px}.package-header{display:flex;align-items:flex-start;justify-content:space-between;gap:16px}.package-identity{display:flex;align-items:center;min-width:0;gap:12px}.package-identity>ha-icon{color:var(--accent);--mdc-icon-size:28px}.package-identity span{color:var(--muted);font-size:12px}.status-chip{display:inline-flex;align-items:center;min-height:24px;padding:3px 9px;border-radius:12px;color:var(--primary-text-color);background:var(--secondary-background-color);font-size:12px;white-space:nowrap}.status-chip.success,.status-chip.current{color:var(--success);background:color-mix(in srgb,var(--success) 12%,transparent)}.status-chip.update{color:var(--accent);background:color-mix(in srgb,var(--accent) 12%,transparent)}.status-chip.attention{color:var(--warning);background:color-mix(in srgb,var(--warning) 12%,transparent)}.status-chip.unavailable{color:var(--error);background:color-mix(in srgb,var(--error) 12%,transparent)}.repository{overflow-wrap:anywhere;margin:12px 0 16px 40px;color:var(--muted);font-size:13px;line-height:18px}
    .package-details{display:flex;align-items:end;justify-content:space-between;gap:16px;padding:14px 0;border-top:1px solid var(--border);border-bottom:1px solid var(--border)}dl{display:grid;grid-template-columns:repeat(3,minmax(90px,1fr));gap:24px;margin:0}dl div{min-width:0}dt{color:var(--muted);font-size:11px;font-weight:500}dd{overflow:hidden;margin:4px 0 0;text-overflow:ellipsis;font-family:var(--code-font-family,monospace);font-size:13px}.last-checked{display:flex;align-items:center;gap:5px;margin:0;color:var(--muted);font-size:12px;white-space:nowrap}.last-checked ha-icon{--mdc-icon-size:16px}.identifiers{display:grid;gap:8px;margin-top:14px}.copy-row{display:flex;align-items:center;min-width:0;gap:8px;padding:8px 8px 8px 12px;border-radius:4px;background:var(--secondary-background-color)}.copy-row>div{display:grid;flex:1;min-width:0;gap:2px}.copy-row span{color:var(--muted);font-size:11px}code{overflow:hidden;text-overflow:ellipsis;color:var(--primary-text-color);font-family:var(--code-font-family,monospace);font-size:12px;white-space:nowrap}.help-text{margin:0 4px;color:var(--muted);font-size:12px;line-height:18px}.install-result{display:grid;gap:8px;margin-top:16px;padding-top:16px;border-top:1px solid var(--border)}.adoption-warning{display:flex;align-items:flex-start;gap:12px;margin-bottom:20px;padding:14px 16px;border-left:4px solid var(--warning);border-radius:4px;background:color-mix(in srgb,var(--warning) 8%,transparent)}.adoption-warning>ha-icon{flex:0 0 auto;margin-top:1px;color:var(--warning);--mdc-icon-size:22px}.adoption-warning ul{margin:0;padding-left:20px;display:grid;gap:5px;font-size:13px;line-height:19px;color:var(--primary-text-color)}.confirm-field{grid-column:1/-1;display:flex;align-items:flex-start;gap:10px;min-height:0;font-size:13px;line-height:19px;color:var(--primary-text-color)}.confirm-field input{flex:0 0 auto;width:18px;min-height:18px;margin:2px 0 0}.confirm-field span{font-size:13px;font-weight:400;color:var(--primary-text-color)}
    .operation-feedback,.package-error{display:flex;align-items:flex-start;gap:9px;margin-top:12px;padding:10px 12px;border-radius:4px;font-size:13px;line-height:18px}.operation-feedback{color:var(--primary-text-color);background:var(--secondary-background-color)}.operation-feedback.error,.package-error{color:var(--error);background:color-mix(in srgb,var(--error) 9%,transparent)}.operation-feedback.success{color:var(--success);background:color-mix(in srgb,var(--success) 9%,transparent)}.operation-feedback>ha-icon,.package-error>ha-icon{flex:0 0 auto;--mdc-icon-size:19px}.operation-feedback>div{display:grid;flex:1;gap:4px}.operation-feedback time{font-size:11px;opacity:.8}progress{width:100%;height:4px;accent-color:var(--accent)}.channel-control{display:grid;grid-template-columns:minmax(180px,1fr) auto;gap:12px;align-items:end;margin-top:16px}.package-actions{display:flex;justify-content:flex-end;gap:8px;margin-top:16px;padding-top:16px;border-top:1px solid var(--border)}.empty-state{display:grid;place-items:center;padding:48px 20px;text-align:center;box-shadow:none}.empty-state ha-icon{margin-bottom:12px;color:var(--muted);--mdc-icon-size:36px}.empty-state h3{margin-bottom:4px}.empty-state p{margin-bottom:0;color:var(--muted)}
    .dialog-backdrop{position:fixed;inset:0;z-index:100;display:grid;place-items:center;padding:20px;background:rgba(0,0,0,.56)}.dialog{width:min(520px,100%);max-height:calc(100vh - 40px);overflow:auto;padding:24px;border-radius:var(--ha-card-border-radius,12px);color:var(--primary-text-color);background:var(--card-background-color);box-shadow:var(--ha-card-box-shadow,0 8px 24px rgba(0,0,0,.28))}.dialog-title{display:flex;align-items:center;gap:12px}.dialog-title ha-icon{color:var(--error);--mdc-icon-size:28px}.dialog-title h2{margin:0}.dialog>p{margin:16px 0;color:var(--muted);font-size:14px;line-height:21px}.configured-warning{display:grid;gap:5px;padding:12px;border-left:4px solid var(--warning);border-radius:4px;background:color-mix(in srgb,var(--warning) 10%,transparent);font-size:13px;line-height:19px}.configured-warning .text-button{justify-self:start;margin-left:-8px}.dialog-actions{display:flex;justify-content:flex-end;gap:8px;margin-top:24px}.visually-hidden{position:absolute;width:1px;height:1px;padding:0;overflow:hidden;clip:rect(0,0,0,0);white-space:nowrap;border:0}
    @media(max-width:850px){form{grid-template-columns:1fr 1fr}.repository-field{grid-column:1/-1}.filters{grid-template-columns:1fr 1fr}.search-field{grid-column:1/-1}.package-details{align-items:flex-start;flex-direction:column}}
    @media(max-width:600px){.page{padding:16px 12px 36px}.page-header,.section-heading{align-items:stretch;flex-direction:column}.summary{order:-1}.section-card,.package-card{padding:16px}form,.filters{grid-template-columns:1fr}.repository-field,.search-field{grid-column:auto}.form-actions .primary-button{width:100%}.inventory-heading .secondary-button{align-self:flex-start}.package-header{align-items:flex-start;flex-direction:column}.repository{margin-left:0}dl{width:100%;grid-template-columns:repeat(3,minmax(0,1fr));gap:10px}.last-checked{white-space:normal}.channel-control{grid-template-columns:1fr}.package-actions{display:grid;grid-template-columns:1fr 1fr}.package-actions .danger-button{grid-column:1/-1}.dialog-actions{flex-direction:column-reverse}.dialog-actions button{width:100%}.notice{align-items:flex-start;flex-wrap:wrap}.notice .text-button{margin-left:32px}}
  `;
}

declare global {
  interface HTMLElementTagNameMap {
    "private-installer-panel": PrivateInstallerPanel;
  }
}
