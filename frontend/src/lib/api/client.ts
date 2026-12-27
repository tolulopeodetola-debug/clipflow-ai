import { appConfig } from "@/config/app";
import { getActiveProfileSlug } from "@/lib/profile-store";

export class ApiError extends Error {
  constructor(
    public status: number,
    message: string,
    public details?: unknown
  ) {
    super(message);
    this.name = "ApiError";
  }
}

export async function apiRequest<T>(
  path: string,
  options: RequestInit = {}
): Promise<T> {
  const base = appConfig.apiBaseUrl.replace(/\/$/, "");

  const url = `${base}/${path.replace(/^\//, "")}`;

  const headers = new Headers(options.headers);

  if (
    options.body &&
    !(options.body instanceof FormData) &&
    !headers.has("Content-Type")
  ) {
    headers.set("Content-Type", "application/json");
  }

  headers.set("Accept", "application/json");
  if (!headers.has("X-ClipFlow-Profile")) {
    headers.set("X-ClipFlow-Profile", getActiveProfileSlug());
  }

  let response: Response;

  try {
    response = await fetch(url, {
      ...options,
      headers,
      cache: "no-store",
    });
  } catch (error) {
    if (
      error instanceof Error &&
      error.name === "AbortError"
    ) {
      throw error;
    }

    throw new ApiError(
      0,
      "Unable to connect to the ClipFlow backend."
    );
  }

  if (!response.ok) {
    const details = await response.json().catch(() => null);

    const message =
      typeof details?.detail === "string"
        ? details.detail
        : `Request failed with HTTP ${response.status}`;

    throw new ApiError(
      response.status,
      message,
      details
    );
  }

  if (response.status === 204) {
    return undefined as T;
  }

  return response.json() as Promise<T>;
}

export function backendUrl(path: string): string {
  const base = appConfig.backendUrl.replace(/\/$/, "");

  return `${base}/${path.replace(/^\//, "")}`;
}
