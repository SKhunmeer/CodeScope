export interface SecurityHeader {
  key: string;
  value: string;
}

export function buildSecurityHeaders(options?: {
  nodeEnv?: string;
  apiBaseUrl?: string;
}): SecurityHeader[];
