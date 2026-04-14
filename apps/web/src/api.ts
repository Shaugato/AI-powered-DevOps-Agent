import type {
  AdvisorySession,
  AdvisorySessionRequest,
  ArchitecturePlanPack,
  AssistantConversation,
  AssistantConversationCreateRequest,
  AssistantMessageRequest,
  AwsConnectionRequest,
  AwsOnboardingPlan,
  AwsOnboardingRequest,
  AwsProvisioningRequest,
  AwsReadOnlyContext,
  DeploymentRun,
  DeploymentRunRequest,
  EvaluationCase,
  EvaluationRun,
  EvaluationRunRequest,
  RepoContext,
  RepoInput,
  SystemProfile,
  UserProfile,
} from "@autocloud/shared";

const API_BASE_URL = import.meta.env.VITE_API_BASE_URL ?? "http://127.0.0.1:8000";
const DEMO_HEADERS = {
  "X-Demo-User": "platform.architect",
  "X-Demo-Role": "architect",
};
const AUTH_TOKEN_KEY = "autocloud.authToken";

let authMode: "demo" | "oidc" | "unknown" = "unknown";
let authToken = localStorage.getItem(AUTH_TOKEN_KEY) ?? "";

export function configureAuthMode(mode: string): void {
  authMode = mode === "oidc" ? "oidc" : mode === "demo" ? "demo" : "unknown";
}

export function setAuthToken(token: string): void {
  authToken = token;
  localStorage.setItem(AUTH_TOKEN_KEY, token);
}

export function clearAuthToken(): void {
  authToken = "";
  localStorage.removeItem(AUTH_TOKEN_KEY);
}

export function getAuthToken(): string {
  return authToken;
}

async function request<T>(path: string, init?: RequestInit): Promise<T> {
  const headers = new Headers(init?.headers ?? {});
  if (authMode === "demo") {
    for (const [key, value] of Object.entries(DEMO_HEADERS)) {
      headers.set(key, value);
    }
  }
  if (authToken) {
    headers.set("Authorization", `Bearer ${authToken}`);
  }
  if (!headers.has("Content-Type") && init?.body) {
    headers.set("Content-Type", "application/json");
  }

  const response = await fetch(`${API_BASE_URL}${path}`, {
    ...init,
    headers,
  });

  if (!response.ok) {
    const body = await response.text();
    try {
      const parsed = JSON.parse(body) as { detail?: string };
      throw new Error(parsed.detail ?? `Request failed with status ${response.status}`);
    } catch {
      throw new Error(body || `Request failed with status ${response.status}`);
    }
  }

  if (response.status === 204) {
    return undefined as T;
  }

  return (await response.json()) as T;
}

export function createAssistantConversation(payload?: AssistantConversationCreateRequest): Promise<AssistantConversation> {
  return request<AssistantConversation>("/assistant/conversations", {
    method: "POST",
    body: JSON.stringify(payload ?? {}),
  });
}

export function getAssistantConversation(conversationId: string): Promise<AssistantConversation> {
  return request<AssistantConversation>(`/assistant/conversations/${conversationId}`);
}

export function sendAssistantMessage(conversationId: string, payload: AssistantMessageRequest): Promise<AssistantConversation> {
  return request<AssistantConversation>(`/assistant/conversations/${conversationId}/messages`, {
    method: "POST",
    body: JSON.stringify(payload),
  });
}

export function inspectConversationRepo(conversationId: string, payload: RepoInput): Promise<AssistantConversation> {
  return request<AssistantConversation>(`/assistant/conversations/${conversationId}/repo-inspection`, {
    method: "POST",
    body: JSON.stringify(payload),
  });
}

export function connectConversationAws(conversationId: string, payload: AwsConnectionRequest): Promise<AssistantConversation> {
  return request<AssistantConversation>(`/assistant/conversations/${conversationId}/aws-connection`, {
    method: "POST",
    body: JSON.stringify(payload),
  });
}

export function prepareConversationAws(conversationId: string, payload?: AwsOnboardingRequest): Promise<AssistantConversation> {
  return request<AssistantConversation>(`/assistant/conversations/${conversationId}/aws-onboarding`, {
    method: "POST",
    body: JSON.stringify(payload ?? {}),
  });
}

export function provisionConversationAws(conversationId: string, payload?: AwsProvisioningRequest): Promise<AssistantConversation> {
  return request<AssistantConversation>(`/assistant/conversations/${conversationId}/aws-provisioning`, {
    method: "POST",
    body: JSON.stringify(payload ?? {}),
  });
}

export function createPlanFromConversation(conversationId: string): Promise<AssistantConversation> {
  return request<AssistantConversation>(`/assistant/conversations/${conversationId}/plan`, {
    method: "POST",
    body: JSON.stringify({}),
  });
}

export async function transcribeConversationVoice(conversationId: string, audio: Blob, filename = "voice-input.webm"): Promise<AssistantConversation> {
  const headers = new Headers();
  if (authMode === "demo") {
    for (const [key, value] of Object.entries(DEMO_HEADERS)) headers.set(key, value);
  }
  if (authToken) headers.set("Authorization", `Bearer ${authToken}`);
  const form = new FormData();
  form.append("audio", audio, filename);
  const response = await fetch(`${API_BASE_URL}/assistant/conversations/${conversationId}/voice-transcription`, {
    method: "POST",
    headers,
    body: form,
  });
  if (!response.ok) {
    const body = await response.text();
    try {
      const parsed = JSON.parse(body) as { detail?: string };
      throw new Error(parsed.detail ?? `Voice transcription failed with status ${response.status}`);
    } catch {
      throw new Error(body || `Voice transcription failed with status ${response.status}`);
    }
  }
  return (await response.json()) as AssistantConversation;
}

export async function getAssistantSpeech(text: string): Promise<Blob> {
  const headers = new Headers();
  if (authMode === "demo") {
    for (const [key, value] of Object.entries(DEMO_HEADERS)) headers.set(key, value);
  }
  if (authToken) headers.set("Authorization", `Bearer ${authToken}`);
  const response = await fetch(`${API_BASE_URL}/assistant/speech?text=${encodeURIComponent(text)}`, { headers });
  if (!response.ok) {
    const body = await response.text();
    try {
      const parsed = JSON.parse(body) as { detail?: string };
      throw new Error(parsed.detail ?? `Speech synthesis failed with status ${response.status}`);
    } catch {
      throw new Error(body || `Speech synthesis failed with status ${response.status}`);
    }
  }
  return await response.blob();
}
export function createSession(payload: AdvisorySessionRequest): Promise<AdvisorySession> {
  return request<AdvisorySession>("/advisory-sessions", {
    method: "POST",
    body: JSON.stringify(payload),
  });
}

export function getSession(sessionId: string): Promise<AdvisorySession> {
  return request<AdvisorySession>(`/advisory-sessions/${sessionId}`);
}

export function getArtifacts(sessionId: string): Promise<ArchitecturePlanPack> {
  return request<ArchitecturePlanPack>(`/advisory-sessions/${sessionId}/artifacts`);
}

export function inspectRepo(payload: RepoInput): Promise<RepoContext> {
  return request<RepoContext>("/repo-inspections", {
    method: "POST",
    body: JSON.stringify(payload),
  });
}

export function testAwsConnection(payload: AwsConnectionRequest): Promise<AwsReadOnlyContext> {
  return request<AwsReadOnlyContext>("/aws-connections/test", {
    method: "POST",
    body: JSON.stringify(payload),
  });
}

export function getAwsOnboardingPlan(payload?: AwsOnboardingRequest): Promise<AwsOnboardingPlan> {
  return request<AwsOnboardingPlan>("/aws-onboarding/plan", {
    method: "POST",
    body: JSON.stringify(payload ?? {}),
  });
}

export function getCurrentUser(): Promise<UserProfile> {
  return request<UserProfile>("/me");
}

export function getSystemProfile(): Promise<SystemProfile> {
  return request<SystemProfile>("/system-profile");
}

export function getEvaluationCases(): Promise<EvaluationCase[]> {
  return request<EvaluationCase[]>("/evaluations/cases");
}

export function runEvaluations(payload?: EvaluationRunRequest): Promise<EvaluationRun> {
  return request<EvaluationRun>("/evaluations/run", {
    method: "POST",
    body: JSON.stringify(payload ?? {}),
  });
}

export function createDeploymentRun(payload: DeploymentRunRequest): Promise<DeploymentRun> {
  return request<DeploymentRun>("/deployments", {
    method: "POST",
    body: JSON.stringify(payload),
  });
}

export function getDeploymentRun(runId: string): Promise<DeploymentRun> {
  return request<DeploymentRun>(`/deployments/${runId}`);
}

export function listDeploymentRuns(sessionId?: string): Promise<DeploymentRun[]> {
  const query = sessionId ? `?session_id=${encodeURIComponent(sessionId)}` : "";
  return request<DeploymentRun[]>(`/deployments${query}`);
}

export function connectSessionStream(sessionId: string): WebSocket {
  const url = new URL(API_BASE_URL);
  url.protocol = url.protocol === "https:" ? "wss:" : "ws:";
  url.pathname = `/ws/advisory-sessions/${sessionId}`;
  return new WebSocket(url.toString());
}

export async function downloadTerraformBundle(sessionId: string): Promise<void> {
  const headers = new Headers();
  if (authMode === "demo") {
    for (const [key, value] of Object.entries(DEMO_HEADERS)) {
      headers.set(key, value);
    }
  }
  if (authToken) {
    headers.set("Authorization", `Bearer ${authToken}`);
  }
  const response = await fetch(`${API_BASE_URL}/advisory-sessions/${sessionId}/artifacts/terraform.zip`, {
    headers,
  });
  if (!response.ok) {
    throw new Error(`Terraform download failed with status ${response.status}`);
  }
  const blob = await response.blob();
  const objectUrl = URL.createObjectURL(blob);
  const anchor = document.createElement("a");
  anchor.href = objectUrl;
  anchor.download = `${sessionId}-terraform.zip`;
  anchor.click();
  URL.revokeObjectURL(objectUrl);
}




