import { LitElement, css, html, nothing, type PropertyValues } from "lit";
import { customElement, property, state } from "lit/decorators.js";

import type {
  Channel,
  HomeAssistant,
  InstallerState,
  PackageState,
  PackageType,
  ProgressEvent,
} from "./types";

const EMPTY_STATE: InstallerState = { domains: [], packages: [], restart_required: false };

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
  @state() private activeProgress?: ProgressEvent;
  @state() private operationPending = false;
  @state() private removalCandidate?: PackageState;
  private unsubscribeProgress?: () => void;

  public disconnectedCallback(): void {
    super.disconnectedCallback();
    this.unsubscribeProgress?.();
  }

  protected firstUpdated(): void {
    void this.initialize();
  }

  protected updated(changed: PropertyValues<this>): void {
    if (changed.has("hass") && this.hass && this.loading) {
      void this.initialize();
    }
  }

  private async initialize(): Promise<void> {
    if (!this.hass) return;
    await this.loadState();
    if (!this.unsubscribeProgress) {
      this.unsubscribeProgress = await this.hass.connection.subscribeMessage<ProgressEvent>(
        (event) => {
          this.activeProgress = event;
          if (event.phase === "complete" || event.phase === "failed") {
            window.setTimeout(() => {
              this.activeProgress = undefined;
              void this.loadState();
            }, 1100);
          }
        },
        { type: "private_installer/subscribe" },
      );
    }
  }

  private async loadState(): Promise<void> {
    if (!this.hass) return;
    try {
      this.installerState = await this.hass.callWS<InstallerState>({
        type: "private_installer/state",
      });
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
      const matchesQuery =
        !needle ||
        item.display_name.toLocaleLowerCase().includes(needle) ||
        item.repository_url.toLocaleLowerCase().includes(needle);
      const matchesType = this.typeFilter === "all" || item.package_type === this.typeFilter;
      const matchesStatus =
        this.statusFilter === "all" ||
        (this.statusFilter === "updates" && item.update_available) ||
        (this.statusFilter === "attention" && (!item.available || item.restart_required));
      return matchesQuery && matchesType && matchesStatus;
    });
  }

  private async run(command: Record<string, unknown>): Promise<void> {
    if (!this.hass || this.operationPending) return;
    this.operationPending = true;
    this.error = "";
    try {
      await this.hass.callWS(command);
      await this.loadState();
    } catch (error) {
      this.error = this.message(error);
    } finally {
      this.operationPending = false;
    }
  }

  private async install(event: SubmitEvent): Promise<void> {
    event.preventDefault();
    await this.run({
      type: "private_installer/install",
      repository_url: this.repositoryUrl.trim(),
      package_type: this.packageType,
      channel: this.channel,
      repository_path: this.repositoryPath.trim(),
    });
    if (!this.error) {
      this.repositoryUrl = "";
      this.repositoryPath = "";
    }
  }

  private navigateToSettings(): void {
    history.pushState(null, "", "/config/integrations/integration/private_installer");
    window.dispatchEvent(new Event("location-changed"));
  }

  private message(value: unknown): string {
    if (value instanceof Error) return value.message;
    if (typeof value === "object" && value && "message" in value) return String(value.message);
    return String(value);
  }

  protected render() {
    if (this.loading) {
      return html`<main class="shell loading-shell"><div class="loader"></div><p>Opening repository circuit…</p></main>`;
    }
    const updates = this.installerState.packages.filter((item) => item.update_available).length;
    return html`
      <main class="shell">
        <header class="masthead">
          <div class="title-block">
            <div class="eyebrow"><span class="pulse"></span> repository control plane</div>
            <h1>Private<br /><i>Installer</i></h1>
            <p class="lede">Move trusted code from private Git forges into Home Assistant—deliberately, visibly, and on your schedule.</p>
          </div>
          <div class="telemetry" aria-label="Installation summary">
            <div><strong>${this.installerState.packages.length}</strong><span>managed</span></div>
            <div><strong>${updates}</strong><span>updates</span></div>
            <div><strong>${this.installerState.domains.length}</strong><span>domains</span></div>
          </div>
        </header>

        ${this.installerState.restart_required
          ? html`<aside class="signal restart"><span>↻</span><div><b>Restart required</b><small>Integration files changed. Restart Home Assistant when convenient.</small></div></aside>`
          : nothing}
        ${this.error
          ? html`<aside class="signal error"><span>!</span><div><b>Operation stopped</b><small>${this.error}</small></div><button @click=${() => (this.error = "")}>Dismiss</button></aside>`
          : nothing}
        ${this.activeProgress
          ? html`<aside class="progress-strip"><div><b>${this.activeProgress.operation}</b><span>${this.activeProgress.message}</span></div><progress max="100" .value=${this.activeProgress.progress}></progress></aside>`
          : nothing}

        <section class="install-deck">
          <div class="section-mark"><span>01</span><p>install from source</p></div>
          <form @submit=${this.install}>
            <label class="repo-field"><span>Repository URL</span><input required type="url" placeholder="https://forge.example/owner/repository" .value=${this.repositoryUrl} @input=${(event: InputEvent) => (this.repositoryUrl = (event.target as HTMLInputElement).value)} /></label>
            <label><span>Package</span><select .value=${this.packageType} @change=${(event: Event) => (this.packageType = (event.target as HTMLSelectElement).value as PackageType)}><option value="integration">Integration</option><option value="plugin">Frontend plugin</option></select></label>
            <label><span>Channel</span><select .value=${this.channel} @change=${(event: Event) => (this.channel = (event.target as HTMLSelectElement).value as Channel)}><option value="release">Latest release</option><option value="main">main</option><option value="master">master</option></select></label>
            <label><span>Subpath <em>optional</em></span><input placeholder="packages/my-card" .value=${this.repositoryPath} @input=${(event: InputEvent) => (this.repositoryPath = (event.target as HTMLInputElement).value)} /></label>
            <button class="install-button" ?disabled=${this.operationPending}><span>${this.operationPending ? "Working" : "Install"}</span><b>↗</b></button>
          </form>
        </section>

        <section class="domain-ribbon">
          <div class="section-mark"><span>02</span><p>credential domains</p></div>
          <div class="domain-list">
            ${this.installerState.domains.map((domain) => html`<article><span class="provider">${domain.provider}</span><b>${domain.base_url.replace("https://", "")}</b><small>${domain.installed_count} package${domain.installed_count === 1 ? "" : "s"}</small></article>`)}
            <button @click=${this.navigateToSettings}>Manage domains <span>→</span></button>
          </div>
        </section>

        <section class="inventory">
          <div class="inventory-head">
            <div class="section-mark"><span>03</span><p>managed inventory</p></div>
            <button class="refresh" ?disabled=${this.operationPending} @click=${() => this.run({ type: "private_installer/refresh" })}>↻ Check now</button>
          </div>
          <div class="filters">
            <input aria-label="Search packages" placeholder="Search name or repository…" .value=${this.query} @input=${(event: InputEvent) => (this.query = (event.target as HTMLInputElement).value)} />
            <select aria-label="Filter package type" .value=${this.typeFilter} @change=${(event: Event) => (this.typeFilter = (event.target as HTMLSelectElement).value)}><option value="all">All types</option><option value="integration">Integrations</option><option value="plugin">Plugins</option></select>
            <select aria-label="Filter package status" .value=${this.statusFilter} @change=${(event: Event) => (this.statusFilter = (event.target as HTMLSelectElement).value)}><option value="all">Every status</option><option value="updates">Updates ready</option><option value="attention">Needs attention</option></select>
          </div>
          ${this.filteredPackages.length
            ? html`<div class="package-grid">${this.filteredPackages.map((item, index) => this.renderPackage(item, index))}</div>`
            : html`<div class="empty"><span>◇</span><h2>No packages on this circuit</h2><p>Install a repository above, or loosen the current filters.</p></div>`}
        </section>

        ${this.removalCandidate ? this.renderRemovalDialog(this.removalCandidate) : nothing}
      </main>
    `;
  }

  private renderPackage(item: PackageState, index: number) {
    const stateClass = !item.available ? "offline" : item.update_available ? "update" : item.restart_required ? "restart" : "current";
    const stateLabel = !item.available ? "Unavailable" : item.update_available ? "Update ready" : item.restart_required ? "Restart" : "Current";
    return html`<article class="package" style=${`--delay:${Math.min(index * 45, 360)}ms`}>
      <div class="package-top"><span class="kind">${item.package_type}</span><span class=${`state ${stateClass}`}>${stateLabel}</span></div>
      <div class="package-title"><h2>${item.display_name}</h2><p>${item.repository_url.replace("https://", "")}${item.repository_path ? ` / ${item.repository_path}` : ""}</p></div>
      <dl><div><dt>installed</dt><dd>${item.installed_version}</dd></div><div><dt>available</dt><dd>${item.latest_version}</dd></div><div><dt>channel</dt><dd>${item.channel}</dd></div></dl>
      ${item.last_error ? html`<p class="package-error">${item.last_error}</p>` : nothing}
      <div class="package-actions">
        <button class="primary" ?disabled=${this.operationPending || !item.available || !item.update_available} @click=${() => this.run({ type: "private_installer/update", package_id: item.package_id })}>Update</button>
        <button ?disabled=${this.operationPending} @click=${() => this.run({ type: "private_installer/refresh", package_id: item.package_id })}>Check</button>
        <button class="danger" ?disabled=${this.operationPending} @click=${() => (this.removalCandidate = item)}>Remove</button>
      </div>
    </article>`;
  }

  private renderRemovalDialog(item: PackageState) {
    return html`<div class="dialog-backdrop" role="presentation" @click=${(event: MouseEvent) => { if (event.target === event.currentTarget) this.removalCandidate = undefined; }}><section class="dialog" role="dialog" aria-modal="true" aria-labelledby="remove-title"><span class="dialog-mark">REMOVE / ${item.package_type.toUpperCase()}</span><h2 id="remove-title">Disconnect ${item.display_name}?</h2><p>Private Installer will delete every managed file for this package, including a declared persistent directory. Files it does not own will not be touched.</p><div><button @click=${() => (this.removalCandidate = undefined)}>Keep package</button><button class="confirm" @click=${async () => { this.removalCandidate = undefined; await this.run({ type: "private_installer/remove", package_id: item.package_id }); }}>Remove permanently</button></div></section></div>`;
  }

  static styles = css`
    :host { --ink: var(--primary-text-color, #17211d); --paper: var(--card-background-color, #f1efe6); --muted: var(--secondary-text-color, #65706a); --line: color-mix(in srgb, var(--ink) 18%, transparent); --acid: #b7f34a; --amber: #ffb238; --danger: #f16252; display:block; min-height:100%; color:var(--ink); background:var(--primary-background-color, #dddcd4); font-family:"Avenir Next","Century Gothic",sans-serif; }
    * { box-sizing:border-box; }
    button,input,select { font:inherit; }
    button { cursor:pointer; }
    button:disabled { cursor:not-allowed; opacity:.42; }
    .shell { min-height:100vh; padding:clamp(20px,4vw,64px); background:radial-gradient(circle at 82% 8%, color-mix(in srgb, var(--acid) 18%, transparent), transparent 25rem), repeating-linear-gradient(90deg, transparent 0, transparent calc(25% - 1px), color-mix(in srgb, var(--ink) 5%, transparent) 25%); }
    .masthead { display:grid; grid-template-columns:minmax(0,1fr) auto; gap:32px; align-items:end; padding-bottom:42px; border-bottom:2px solid var(--ink); }
    .eyebrow,.section-mark,.kind,.state,.dialog-mark { text-transform:uppercase; letter-spacing:.14em; font-size:11px; font-weight:800; }
    .eyebrow { display:flex; align-items:center; gap:10px; color:var(--muted); }
    .pulse { width:8px; height:8px; border-radius:50%; background:var(--acid); box-shadow:0 0 0 5px color-mix(in srgb, var(--acid) 25%, transparent); animation:pulse 2s infinite; }
    h1 { margin:16px 0 12px; font-family:"Iowan Old Style","Palatino Linotype",serif; font-size:clamp(58px,9vw,126px); line-height:.72; letter-spacing:-.065em; font-weight:700; }
    h1 i { color:transparent; -webkit-text-stroke:1.5px var(--ink); font-weight:400; }
    .lede { max-width:690px; margin:28px 0 0; font-size:clamp(16px,2vw,22px); line-height:1.45; color:var(--muted); }
    .telemetry { display:flex; background:var(--ink); color:var(--paper); transform:rotate(-1.5deg); box-shadow:9px 9px 0 var(--acid); }
    .telemetry div { min-width:100px; padding:22px; border-right:1px solid color-mix(in srgb, var(--paper) 20%, transparent); }
    .telemetry div:last-child { border:0; }
    .telemetry strong,.telemetry span { display:block; }
    .telemetry strong { font:700 34px/1 "Iowan Old Style",serif; }
    .telemetry span { margin-top:8px; color:#b8c0bb; text-transform:uppercase; letter-spacing:.12em; font-size:9px; }
    .signal,.progress-strip { margin-top:22px; display:flex; align-items:center; gap:16px; padding:14px 18px; border:1px solid var(--line); background:var(--paper); box-shadow:4px 4px 0 var(--ink); }
    .signal>span { font:700 30px/1 serif; }
    .signal div { flex:1; }
    .signal b,.signal small { display:block; }
    .signal small { margin-top:3px; color:var(--muted); }
    .signal.restart>span { color:var(--amber); }
    .signal.error>span { color:var(--danger); }
    .signal button { border:0; background:transparent; text-decoration:underline; color:var(--ink); }
    .progress-strip { display:grid; grid-template-columns:1fr minmax(140px,35%); }
    .progress-strip b { text-transform:uppercase; margin-right:10px; }
    progress { width:100%; accent-color:var(--acid); }
    .install-deck,.domain-ribbon,.inventory { margin-top:clamp(46px,7vw,90px); }
    .section-mark { display:flex; align-items:center; gap:14px; margin-bottom:18px; }
    .section-mark span { display:grid; place-items:center; width:28px; height:28px; border:1px solid var(--ink); border-radius:50%; }
    .section-mark p { margin:0; }
    form { display:grid; grid-template-columns:minmax(240px,2fr) repeat(3,minmax(135px,1fr)) auto; background:var(--paper); border:1px solid var(--ink); box-shadow:8px 8px 0 color-mix(in srgb, var(--ink) 18%, transparent); }
    label { min-width:0; display:flex; flex-direction:column; padding:14px 16px; border-right:1px solid var(--line); }
    label>span { margin-bottom:8px; text-transform:uppercase; letter-spacing:.1em; font-size:9px; font-weight:800; color:var(--muted); }
    label em { text-transform:none; letter-spacing:0; font-weight:400; }
    input,select { width:100%; border:0; outline:0; background:transparent; color:var(--ink); }
    input::placeholder { color:color-mix(in srgb, var(--muted) 65%, transparent); }
    .install-button { min-width:120px; border:0; background:var(--acid); color:#17211d; display:flex; justify-content:space-between; align-items:center; padding:0 20px; font-weight:900; text-transform:uppercase; }
    .install-button b { font-size:25px; transition:transform .2s; }
    .install-button:hover b { transform:translate(4px,-4px); }
    .domain-list { display:flex; gap:10px; overflow:auto; padding-bottom:8px; }
    .domain-list article,.domain-list button { flex:0 0 auto; min-width:220px; padding:16px 18px; border:1px solid var(--line); background:color-mix(in srgb, var(--paper) 78%, transparent); color:var(--ink); text-align:left; }
    .domain-list article { display:grid; grid-template-columns:1fr auto; gap:7px; }
    .provider { color:var(--muted); font-size:9px; text-transform:uppercase; letter-spacing:.12em; }
    .domain-list b { grid-column:1/-1; }
    .domain-list small { color:var(--muted); }
    .domain-list button { display:flex; align-items:center; justify-content:space-between; background:var(--ink); color:var(--paper); font-weight:700; }
    .domain-list button span { color:var(--acid); font-size:22px; }
    .inventory-head { display:flex; justify-content:space-between; align-items:start; }
    .refresh { border:1px solid var(--ink); background:transparent; color:var(--ink); padding:10px 14px; font-weight:700; }
    .filters { display:grid; grid-template-columns:1fr 180px 180px; gap:1px; border:1px solid var(--ink); background:var(--ink); }
    .filters input,.filters select { background:var(--paper); padding:13px 15px; }
    .package-grid { display:grid; grid-template-columns:repeat(3,minmax(0,1fr)); gap:14px; margin-top:14px; }
    .package { display:flex; flex-direction:column; min-height:320px; padding:20px; border:1px solid var(--line); background:color-mix(in srgb, var(--paper) 92%, transparent); animation:rise .45s both; animation-delay:var(--delay); transition:transform .2s,box-shadow .2s; }
    .package:hover { transform:translateY(-3px); box-shadow:5px 5px 0 var(--ink); }
    .package-top { display:flex; justify-content:space-between; align-items:center; }
    .kind { color:var(--muted); }
    .state { padding:5px 8px; border-radius:20px; background:var(--ink); color:var(--paper); }
    .state.update { background:var(--acid); color:#17211d; }
    .state.restart { background:var(--amber); color:#392300; }
    .state.offline { background:var(--danger); color:white; }
    .package-title { margin:34px 0 22px; }
    .package-title h2 { margin:0; font:700 27px/1.05 "Iowan Old Style",serif; }
    .package-title p { overflow-wrap:anywhere; margin:8px 0 0; color:var(--muted); font:11px/1.35 ui-monospace,monospace; }
    dl { display:grid; grid-template-columns:1fr 1fr 1fr; gap:8px; margin:0; }
    dl div { min-width:0; }
    dt { color:var(--muted); text-transform:uppercase; letter-spacing:.1em; font-size:8px; }
    dd { overflow:hidden; text-overflow:ellipsis; margin:5px 0 0; font:12px ui-monospace,monospace; }
    .package-error { padding:8px; background:color-mix(in srgb,var(--danger) 13%,transparent); color:var(--danger); font-size:11px; }
    .package-actions { display:flex; gap:7px; margin-top:auto; padding-top:24px; }
    .package-actions button { flex:1; border:1px solid var(--line); padding:9px; background:transparent; color:var(--ink); font-size:11px; font-weight:700; }
    .package-actions .primary { background:var(--ink); color:var(--paper); }
    .package-actions .danger { color:var(--danger); }
    .empty { padding:70px 20px; text-align:center; border:1px dashed var(--line); background:color-mix(in srgb,var(--paper) 50%,transparent); }
    .empty>span { font-size:42px; }
    .empty h2 { margin:10px 0 4px; font-family:"Iowan Old Style",serif; }
    .empty p { margin:0; color:var(--muted); }
    .dialog-backdrop { position:fixed; inset:0; z-index:10; display:grid; place-items:center; padding:20px; background:color-mix(in srgb,#111 74%,transparent); backdrop-filter:blur(5px); }
    .dialog { width:min(560px,100%); padding:32px; background:var(--paper); color:var(--ink); border-top:8px solid var(--danger); box-shadow:14px 14px 0 #0f1713; }
    .dialog h2 { margin:20px 0 10px; font:700 38px/1 "Iowan Old Style",serif; }
    .dialog p { color:var(--muted); line-height:1.55; }
    .dialog>div { display:flex; justify-content:flex-end; gap:9px; margin-top:28px; }
    .dialog button { border:1px solid var(--line); padding:11px 15px; background:transparent; color:var(--ink); }
    .dialog .confirm { background:var(--danger); color:white; border-color:var(--danger); font-weight:800; }
    .loading-shell { display:grid; place-items:center; align-content:center; gap:16px; }
    .loader { width:42px; height:42px; border:2px solid var(--line); border-top-color:var(--ink); border-radius:50%; animation:spin .8s linear infinite; }
    @keyframes spin { to { transform:rotate(360deg); } }
    @keyframes pulse { 50% { box-shadow:0 0 0 9px transparent; } }
    @keyframes rise { from { opacity:0; transform:translateY(12px); } }
    @media (max-width:1050px) { form { grid-template-columns:1fr 1fr; } label { border-bottom:1px solid var(--line); } .repo-field { grid-column:1/-1; } .install-button { min-height:56px; } .package-grid { grid-template-columns:repeat(2,minmax(0,1fr)); } }
    @media (max-width:700px) { .shell { padding:20px 14px 50px; background:var(--primary-background-color,#dddcd4); } .masthead { grid-template-columns:1fr; } h1 { font-size:64px; } .telemetry { width:calc(100% - 7px); transform:none; } .telemetry div { min-width:0; flex:1; padding:15px; } .progress-strip { grid-template-columns:1fr; } form { grid-template-columns:1fr; } .repo-field { grid-column:auto; } label { border-right:0; } .install-button { min-height:58px; } .filters { grid-template-columns:1fr; } .package-grid { grid-template-columns:1fr; } .package { min-height:300px; } .dialog { padding:24px; } .dialog>div { flex-direction:column-reverse; } }
    @media (prefers-reduced-motion:reduce) { *,*::before,*::after { animation-duration:.01ms !important; transition-duration:.01ms !important; } }
  `;
}

declare global {
  interface HTMLElementTagNameMap {
    "private-installer-panel": PrivateInstallerPanel;
  }
}
