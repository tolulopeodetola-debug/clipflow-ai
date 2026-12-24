export const appConfig = {
  name:
    process.env.NEXT_PUBLIC_APP_NAME ||
    "ClipFlow AI",

  description:
    "AI-powered content production and social media automation",

  apiBaseUrl:
    process.env.NEXT_PUBLIC_API_BASE_URL ||
    "http://127.0.0.1:8000/api/v1",

  backendUrl:
    process.env.NEXT_PUBLIC_BACKEND_URL ||
    "http://127.0.0.1:8000",

  version: "0.1.0",
} as const;
