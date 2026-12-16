import { NextRequest } from "next/server";

let cachedBackendRoot: string | null = null;

function normalizeBackendRoot(raw: string | undefined | null): string | null {
  if (!raw) return null;
  const trimmed = raw.trim().replace(/\/+$/, "");
  if (!trimmed.startsWith("http://") && !trimmed.startsWith("https://")) {
    return null;
  }
  return trimmed.replace(/\/api\/v1$/, "");
}

function getCandidateBackendRoots(): string[] {
  const candidates: string[] = [];
  const addCandidate = (url: string | undefined | null) => {
    const norm = normalizeBackendRoot(url);
    if (norm && !candidates.includes(norm)) {
      candidates.push(norm);
    }
  };

  if (cachedBackendRoot) {
    addCandidate(cachedBackendRoot);
  }

  // 1. Variables d'entorn explícites d'infraestructura interna
  addCandidate(process.env.INTERNAL_API_URL);
  addCandidate(process.env.INTERNAL_BACKEND_URL);
  addCandidate(process.env.BACKEND_URL);

  // 2. Noms de servei interns Docker Swarm (EasyPanel) i Docker Compose
  addCandidate("http://sevalor_sevalor-backend:8000");
  addCandidate("http://sevalor-backend:8000");
  addCandidate("http://sevalor_backend:8000");
  addCandidate("http://backend:8000");

  // 3. Variable pública configurada a EasyPanel / Dockerfile
  addCandidate(process.env.NEXT_PUBLIC_API_URL);
  addCandidate("https://sevalor-sevalor-backend.80opze.easypanel.host");

  // 4. Fallbacks per a desenvolupament local
  addCandidate("http://127.0.0.1:8000");
  addCandidate("http://127.0.0.1:8001");

  return candidates;
}

function buildForwardHeaders(request: NextRequest): Headers {
  const headers = new Headers();
  const hopByHop = new Set([
    "connection",
    "keep-alive",
    "proxy-authenticate",
    "proxy-authorization",
    "te",
    "trailer",
    "transfer-encoding",
    "upgrade",
    "host",
    "content-length",
  ]);

  request.headers.forEach((value, key) => {
    if (!hopByHop.has(key.toLowerCase())) {
      headers.set(key, value);
    }
  });

  const originalHost =
    request.headers.get("x-forwarded-host") ||
    request.headers.get("host") ||
    request.nextUrl.host ||
    "";
  if (originalHost) {
    headers.set("x-forwarded-host", originalHost);
  }

  const forwardedProto =
    request.headers.get("x-forwarded-proto") ||
    request.nextUrl.protocol.replace(":", "") ||
    "https";
  headers.set("x-forwarded-proto", forwardedProto);

  return headers;
}

function buildResponseHeaders(upstreamHeaders: Headers): Headers {
  const responseHeaders = new Headers();
  const excluded = new Set([
    "connection",
    "keep-alive",
    "transfer-encoding",
    "content-encoding",
    "content-length",
  ]);

  upstreamHeaders.forEach((value, key) => {
    if (!excluded.has(key.toLowerCase())) {
      responseHeaders.append(key, value);
    }
  });

  return responseHeaders;
}

export async function proxyToBackend(
  request: NextRequest,
  prefix: string,
  pathSegments?: string[]
): Promise<Response> {
  const cleanPrefix = prefix.replace(/^\/+|\/+$/g, "");
  const joinedPath = (pathSegments || []).join("/");
  const targetPath = joinedPath ? `/${cleanPrefix}/${joinedPath}` : `/${cleanPrefix}`;
  const search = request.nextUrl.search || "";

  const method = request.method.toUpperCase();
  const hasBody = method !== "GET" && method !== "HEAD" && method !== "OPTIONS";
  const bodyBuffer = hasBody ? await request.arrayBuffer() : undefined;
  const forwardHeaders = buildForwardHeaders(request);

  const candidates = getCandidateBackendRoots();
  let lastUpstreamResponse: Response | null = null;
  let lastError: unknown = null;

  const isLongRunningEndpoint =
    targetPath.includes("/copilot/") ||
    targetPath.includes("/generar-ia") ||
    targetPath.includes("/pressupost-intelligent") ||
    targetPath.includes("/import") ||
    targetPath.includes("/ocr") ||
    targetPath.includes("/pdf") ||
    targetPath.includes("/enviar-email") ||
    targetPath.includes("/sincronitzar-disc") ||
    targetPath.includes("/prospeccio/");
  const timeoutMs = isLongRunningEndpoint ? 200000 : 25000;

  for (const baseRoot of candidates) {
    const targetUrl = `${baseRoot}${targetPath}${search}`;
    const attemptStartedAt = Date.now();
    try {
      const controller = new AbortController();
      const timeoutId = setTimeout(() => controller.abort(), timeoutMs);

      let upstreamRes: Response;
      try {
        upstreamRes = await fetch(targetUrl, {
          method,
          headers: forwardHeaders,
          body: bodyBuffer ? bodyBuffer.slice(0) : undefined,
          redirect: "manual",
          signal: controller.signal,
          cache: "no-store",
        });

        // Seguir redireccions internes 307/308 (ex. trailing slash de FastAPI) preservant Authorization i body
        if (upstreamRes.status === 307 || upstreamRes.status === 308) {
          const location = upstreamRes.headers.get("location");
          if (location) {
            const parsedLoc = new URL(location, baseRoot);
            const redirectTarget = `${baseRoot}${parsedLoc.pathname}${parsedLoc.search}`;
            upstreamRes = await fetch(redirectTarget, {
              method,
              headers: forwardHeaders,
              body: bodyBuffer ? bodyBuffer.slice(0) : undefined,
              redirect: "manual",
              signal: controller.signal,
              cache: "no-store",
            });
          }
        }
      } finally {
        clearTimeout(timeoutId);
      }

      // Si l'upstream retorna un 503 JSON de FastAPI (p.ex. NODE_IA_OFFLINE, COPILOT_DESACTIVAT, NODE_EMPRESA_OFFLINE),
      // ja hem contactat el backend real i no cal reintentar altres candidats.
      const contentType = (upstreamRes.headers.get("content-type") || "").toLowerCase();
      const isAppJsonError = upstreamRes.status === 503 && contentType.includes("application/json");

      // En endpoints llargs (OCR, Copilot, imports) o mutacions, un 504 indica que el backend ja ha rebut
      // i processat la petició fins al timeout; NO reintentar altres candidats per evitar crides LLM duplicades.
      if (upstreamRes.status === 504 && (isLongRunningEndpoint || hasBody)) {
        const resBody = method === "HEAD" ? null : await upstreamRes.arrayBuffer();
        return new Response(resBody, {
          status: upstreamRes.status,
          statusText: upstreamRes.statusText,
          headers: buildResponseHeaders(upstreamRes.headers),
        });
      }

      // Si l'upstream respon amb 502, 503 no-JSON o 504 (ex. Traefik Bad Gateway), provar el següent candidat
      if ([502, 503, 504].includes(upstreamRes.status) && !isAppJsonError) {
        if (cachedBackendRoot === baseRoot) {
          cachedBackendRoot = null;
        }
        lastUpstreamResponse = upstreamRes;
        continue;
      }

      cachedBackendRoot = baseRoot;
      const resBody = method === "HEAD" ? null : await upstreamRes.arrayBuffer();
      return new Response(resBody, {
        status: upstreamRes.status,
        statusText: upstreamRes.statusText,
        headers: buildResponseHeaders(upstreamRes.headers),
      });
    } catch (err) {
      if (cachedBackendRoot === baseRoot) {
        cachedBackendRoot = null;
      }
      lastError = err;
      const elapsedMs = Date.now() - attemptStartedAt;
      const isAbortOrLongTimeout =
        (err instanceof Error && err.name === "AbortError") || elapsedMs >= 5000;
      // Si la petició ha esgotat el timeout propi (AbortError) o ha estat esperant >=5s sobre un
      // endpoint llarg/mutació (p.ex. headersTimeout d'undici), no reintentar altres candidats
      // per evitar duplicar peticions OCR/LLM concurrents sobre el mateix node local.
      if (isAbortOrLongTimeout && (isLongRunningEndpoint || hasBody)) {
        return Response.json(
          {
            detail:
              "La petició ha superat el temps màxim d'espera del servidor. Si estàs important un fitxer amb el Copilot, comprova que LM Studio respongui o torna-ho a provar.",
            code: "BACKEND_TIMEOUT",
            error: err instanceof Error ? err.message : String(err || ""),
          },
          { status: 504 }
        );
      }
      continue;
    }
  }

  if (lastUpstreamResponse) {
    const resBody = method === "HEAD" ? null : await lastUpstreamResponse.arrayBuffer();
    return new Response(resBody, {
      status: lastUpstreamResponse.status,
      statusText: lastUpstreamResponse.statusText,
      headers: buildResponseHeaders(lastUpstreamResponse.headers),
    });
  }

  return Response.json(
    {
      detail: "El servidor backend no està disponible temporalment.",
      code: "BACKEND_UNREACHABLE",
      error: lastError instanceof Error ? lastError.message : String(lastError || ""),
    },
    { status: 503 }
  );
}
