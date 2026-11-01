export type PackageType = "integration" | "plugin";
export type Channel = "release" | "main" | "master";

export interface HassConnection {
  subscribeMessage<T>(callback: (message: T) => void, command: Record<string, unknown>): Promise<() => void>;
}

export interface HomeAssistant {
  callWS<T>(command: Record<string, unknown>): Promise<T>;
  connection: HassConnection;
  language: string;
}

export interface DomainState {
  domain_id: string;
  provider: "github" | "forgejo";
  base_url: string;
  status: string;
  installed_count: number;
}

export interface PackageState {
  package_id: string;
  display_name: string;
  provider: "github" | "forgejo";
  base_url: string;
  repository_url: string;
  repository_path: string;
  package_type: PackageType;
  integration_domain: string | null;
  channel: Channel;
  installed_version: string;
  latest_version: string;
  update_available: boolean;
  available: boolean;
  status: string;
  restart_required: boolean;
  can_remove: boolean;
  configured: boolean;
  config_entry_count: number;
  resource_url: string | null;
  release_url: string | null;
  last_error: string | null;
  last_checked: string | null;
}

export interface InstallerState {
  domains: DomainState[];
  packages: PackageState[];
  restart_required: boolean;
}

export interface OperationResult {
  operation_id: string;
  package_id: string;
  changed: boolean;
  installed_version: string | null;
  latest_version: string | null;
  restart_required: boolean;
  resource_url: string | null;
}

export interface AdoptionResult {
  operation_id: string;
  package_id: string;
  changed: boolean;
  installed_version: string | null;
  latest_version: string | null;
  restart_required: boolean;
  resource_url: string | null;
  operation: string;
  installed_sha: string | null;
  payload_sha256: string | null;
  adoption_archive: string | null;
}

export interface ProgressEvent {
  operation_id: string;
  package_id: string;
  operation: string;
  phase: string;
  progress: number;
  message: string;
}
