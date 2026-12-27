// API client for Logbook backend
import { API_BASE, appPath } from './paths';

export class ApiError extends Error {
  constructor(message: string, public readonly status: number) {
    super(message);
    this.name = 'ApiError';
  }
}

interface FetchOptions {
  method?: string;
  body?: unknown;
  token?: string;
  idempotencyKey?: string;
}

let refreshInFlight: Promise<string | null> | null = null;

async function refreshAccessToken(): Promise<string | null> {
  if (typeof window === 'undefined') return null;
  if (refreshInFlight) return refreshInFlight;
  const refreshToken = localStorage.getItem('refresh_token');
  if (!refreshToken) return null;

  refreshInFlight = (async () => {
    try {
      const refreshRes = await fetch(`${API_BASE}/auth/refresh`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ refresh_token: refreshToken }),
      });
      if (!refreshRes.ok) return null;
      const newTokens = await refreshRes.json();
      if (!newTokens?.access_token) return null;
      localStorage.setItem('token', newTokens.access_token);
      if (newTokens.refresh_token) {
        localStorage.setItem('refresh_token', newTokens.refresh_token);
      }
      return newTokens.access_token as string;
    } catch (err) {
      console.error('Token refresh failed:', err);
      return null;
    } finally {
      refreshInFlight = null;
    }
  })();
  return refreshInFlight;
}

function clearAuthAndRedirect() {
  if (typeof window === 'undefined') return;
  localStorage.removeItem('token');
  localStorage.removeItem('refresh_token');
  if (window.location.pathname !== appPath('/login')) {
    window.location.href = appPath('/login');
  }
}

export async function fetchWithAuth(path: string, init: RequestInit, token?: string, skipRefresh = false): Promise<Response> {
  const authToken = token || (typeof window !== 'undefined' ? localStorage.getItem('token') || undefined : undefined);
  const headers = new Headers(init.headers || {});
  if (authToken && !headers.has('Authorization')) {
    headers.set('Authorization', `Bearer ${authToken}`);
  }
  let res = await fetch(`${API_BASE}${path}`, { ...init, headers });
  if (res.status === 401 && !skipRefresh && !path.startsWith('/auth/login') && !path.startsWith('/auth/refresh')) {
    const renewed = await refreshAccessToken();
    if (renewed) {
      headers.set('Authorization', `Bearer ${renewed}`);
      res = await fetch(`${API_BASE}${path}`, { ...init, headers });
    }
    if (res.status === 401) {
      clearAuthAndRedirect();
    }
  }
  return res;
}

async function apiFetch<T = any>(path: string, options: FetchOptions = {}): Promise<T> {
  const { method = 'GET', body } = options;
  const headers: Record<string, string> = {
    'Content-Type': 'application/json',
  };
  if (options.idempotencyKey) headers['Idempotency-Key'] = options.idempotencyKey;

  const res = await fetchWithAuth(
    path,
    {
      method,
      headers,
      body: body ? JSON.stringify(body) : undefined,
    },
    options.token,
  );

  if (!res.ok) {
    const text = await res.text();
    let error: any = {};
    try {
      error = text ? JSON.parse(text) : {};
    } catch {
      error = { detail: text || `API error: ${res.status}` };
    }
    let msg = `API error: ${res.status}`;
    if (typeof error.detail === 'string') {
      msg = error.detail;
    } else if (Array.isArray(error.detail)) {
      msg = error.detail.map((e: any) => e.msg || JSON.stringify(e)).join(', ');
    } else if (error.detail) {
      msg = JSON.stringify(error.detail);
    }
    throw new ApiError(msg, res.status);
  }

  if (res.status === 204) {
    return {} as T;
  }

  const text = await res.text();
  if (!text) {
    return {} as T;
  }

  try {
    return JSON.parse(text);
  } catch (err) {
    return {} as T;
  }
}

// Auth & Profile API
export interface SocialLinks {
  youtube_url?: string | null;
  facebook_url?: string | null;
  instagram_url?: string | null;
  website_url?: string | null;
  webhook_url?: string | null;
}

export interface UserProfile {
  id: string;
  username: string;
  email: string;
  full_name?: string | null;
  role?: string;
  is_active?: boolean;
  handle?: string | null;
  bio?: string | null;
  home_port?: string | null;
  traveler_mode?: 'sailor' | 'traveler' | string;
  social_links?: SocialLinks | null;
  avatar_url?: string | null;
  created_at?: string | null;
}

export const authApi = {
  login: (username: string, password: string) =>
    apiFetch<{ access_token: string; refresh_token: string }>('/auth/login/json', {
      method: 'POST',
      body: { username, password },
    }),

  register: (data: { username: string; email: string; password: string; full_name?: string }) =>
    apiFetch('/auth/register', { method: 'POST', body: data }),

  getMe: (token: string) =>
    apiFetch<UserProfile>('/auth/me', { token }),

  updateProfile: (
    data: {
      full_name?: string | null;
      handle?: string | null;
      bio?: string | null;
      home_port?: string | null;
      traveler_mode?: 'sailor' | 'traveler';
      social_links?: SocialLinks;
    },
    token: string,
  ) => apiFetch<UserProfile>('/auth/me/profile', { method: 'PUT', body: data, token }),

  uploadAvatar: async (file: File, token?: string): Promise<UserProfile> => {
    const fd = new FormData();
    fd.append('file', file);
    const res = await fetchWithAuth('/auth/me/avatar', { method: 'POST', body: fd }, token);
    if (!res.ok) {
      const err = await res.json().catch(() => ({ detail: `HTTP ${res.status}` }));
      throw new ApiError(err.detail || 'Nahrání loga/avataru selhalo', res.status);
    }
    return res.json();
  },

  deleteAccount: (token: string) =>
    apiFetch('/auth/me', { method: 'DELETE', token }),
};

// Vessels API
export const vesselsApi = {
  list: (token: string) => apiFetch('/vessels', { token }),
  create: (data: Record<string, unknown>, token: string) =>
    apiFetch('/vessels', { method: 'POST', body: data, token }),
  get: (id: string, token: string) => apiFetch(`/vessels/${id}`, { token }),
  update: (id: string, data: Record<string, unknown>, token: string) =>
    apiFetch(`/vessels/${id}`, { method: 'PUT', body: data, token }),
  delete: (id: string, token: string) =>
    apiFetch(`/vessels/${id}`, { method: 'DELETE', token }),
};

// Logbooks API
export const logbooksApi = {
  list: (token: string, vesselId?: string) =>
    apiFetch(`/logbooks${vesselId ? `?vessel_id=${vesselId}` : ''}`, { token }),
  create: (data: Record<string, unknown>, token: string) =>
    apiFetch('/logbooks', { method: 'POST', body: data, token }),
  get: (id: string, token: string) => apiFetch(`/logbooks/${id}`, { token }),
  update: (id: string, data: Record<string, unknown>, token: string) =>
    apiFetch(`/logbooks/${id}`, { method: 'PUT', body: data, token }),
  close: (id: string, token: string) =>
    apiFetch(`/logbooks/${id}/close`, { method: 'POST', token }),
  delete: (id: string, token: string) =>
    apiFetch(`/logbooks/${id}`, { method: 'DELETE', token }),
};

// Entries API
export const entriesApi = {
  list: (logbookId: string, token: string) =>
    apiFetch(`/entries/logbook/${logbookId}`, { token }),
  create: (logbookId: string, data: Record<string, unknown>, token: string, idempotencyKey?: string) =>
    apiFetch(`/entries/logbook/${logbookId}`, { method: 'POST', body: data, token, idempotencyKey }),
  update: (id: string, data: Record<string, unknown>, token: string) =>
    apiFetch(`/entries/${id}`, { method: 'PUT', body: data, token }),
  delete: (id: string, token: string) =>
    apiFetch(`/entries/${id}`, { method: 'DELETE', token }),
};

// GPS API
export const gpsApi = {
  add: (data: Record<string, unknown>, token: string) =>
    apiFetch('/gps', { method: 'POST', body: data, token }),
  getTrack: (vesselId: string, token: string) =>
    apiFetch(`/gps/vessel/${vesselId}`, { token }),
  getLatest: (vesselId: string, token: string) =>
    apiFetch(`/gps/vessel/${vesselId}/latest`, { token }),
  delete: (pointId: number, token: string) =>
    apiFetch(`/gps/${pointId}`, { method: 'DELETE', token }),
};

// AI & Automation API
export interface VesselAutomationState {
  vessel_id: string;
  state: 'UNKNOWN' | 'MOORED' | 'ANCHORED' | 'UNDERWAY_SAIL' | 'UNDERWAY_MOTOR' | string;
  state_since: string | null;
  auto_log_enabled: boolean;
  hourly_interval_min: number;
  evening_chronicle_enabled: boolean;
  morning_briefing_enabled: boolean;
  last_auto_entry_at: string | null;
  last_chronicle_date: string | null;
  last_briefing_date: string | null;
  last_briefing_text: string | null;
  last_briefing_at: string | null;
}

export interface AiStatusResponse {
  ai_enabled: boolean;
  provider: string;
  configured: boolean;
  voice_configured: boolean;
  bridge_configured: boolean;
  bridge_ok: boolean | null;
  logged_in: boolean | null;
  ffmpeg: boolean | null;
  bridge_error: string | null;
  models: {
    default: string;
    complex: string;
  };
  rate_limits: {
    general_per_hour: number;
    voice_per_hour: number;
  };
  public_registration_enabled: boolean;
}

export const aiApi = {
  getStatus: (token: string, refresh = false) =>
    apiFetch<AiStatusResponse>(`/ai/status${refresh ? '?refresh=1' : ''}`, { token }),

  generate: (data: Record<string, unknown>, token: string) =>
    apiFetch('/ai/generate-entry', { method: 'POST', body: data, token }),

  voiceToLog: async (audioBlob: Blob, filename: string, token?: string): Promise<{ text: string; suggested_category?: string }> => {
    const fd = new FormData();
    fd.append('file', audioBlob, filename);
    const res = await fetchWithAuth('/ai/voice-to-log', { method: 'POST', body: fd }, token);
    if (!res.ok) {
      const err = await res.json().catch(() => ({ detail: `HTTP ${res.status}` }));
      throw new ApiError(err.detail || 'Přepis hlasu selhal', res.status);
    }
    return res.json();
  },

  getAutomation: (vesselId: string, token: string) =>
    apiFetch<VesselAutomationState>(`/ai/vessel/${vesselId}/automation`, { token }),

  updateAutomation: (
    vesselId: string,
    data: Partial<Pick<VesselAutomationState, 'auto_log_enabled' | 'hourly_interval_min' | 'evening_chronicle_enabled' | 'morning_briefing_enabled'>>,
    token: string,
  ) => apiFetch<VesselAutomationState>(`/ai/vessel/${vesselId}/automation`, { method: 'PUT', body: data, token }),

  generateBriefing: (vesselId: string, token: string, language = 'cs') =>
    apiFetch<{ briefing: string; ai_powered: boolean; generated_at: string; comfort_index?: any; pressure_trend?: any; marine?: any }>(
      `/ai/vessel/${vesselId}/briefing?language=${encodeURIComponent(language)}`,
      { method: 'POST', token },
    ),

  generateChronicle: (
    logbookId: string,
    data: { date?: string; save_as_entry?: boolean; language?: string },
    token: string,
  ) =>
    apiFetch<{ text: string; stats: Record<string, any>; entry_id: string | null; ai_powered: boolean }>(
      `/ai/logbook/${logbookId}/chronicle`,
      { method: 'POST', body: data, token },
    ),
};

// Media / EXIF Photo Pinning API
export interface MediaItem {
  id: string;
  entry_id: string;
  logbook_id: string | null;
  type: string | null;
  url: string;
  thumbnail_url: string | null;
  file_size: number | null;
  gps_latitude: number | null;
  gps_longitude: number | null;
  gps_source?: string | null;
  altitude_m?: number | null;
  caption: string | null;
  taken_at: string | null;
  camera: string | null;
  duration_s?: number | null;
  ai_captioned?: boolean;
  created_at: string | null;
}

export const mediaApi = {
  list: (logbookId: string, token: string) =>
    apiFetch<MediaItem[]>(`/media/logbook/${logbookId}`, { token }),

  upload: async (formData: FormData, token?: string): Promise<MediaItem> => {
    const res = await fetchWithAuth('/media/upload', { method: 'POST', body: formData }, token);
    if (!res.ok) {
      const err = await res.json().catch(() => ({ detail: `HTTP ${res.status}` }));
      throw new ApiError(err.detail || 'Nahrání fotografie selhalo', res.status);
    }
    return res.json();
  },

  describe: (mediaId: string, token: string) =>
    apiFetch<MediaItem>(`/media/${mediaId}/describe`, { method: 'POST', token }),

  delete: (mediaId: string, token: string) =>
    apiFetch<{ status: string }>(`/media/${mediaId}`, { method: 'DELETE', token }),

  fetchBlobUrl: async (apiPath: string, token?: string): Promise<string> => {
    const rel = apiPath.startsWith('/api/v1') ? apiPath.slice('/api/v1'.length) : apiPath;
    const res = await fetchWithAuth(rel, { method: 'GET' }, token);
    if (!res.ok) {
      throw new ApiError(`Nelze načíst obrázek (HTTP ${res.status})`, res.status);
    }
    const blob = await res.blob();
    return URL.createObjectURL(blob);
  },
};

// Export API (authenticated Bearer download; never leaks JWT in query string)
export const exportApi = {
  download: async (format: 'pdf' | 'gpx' | 'csv', logbookId: string, token?: string): Promise<{ blob: Blob; filename: string }> => {
    const res = await fetchWithAuth(`/export/${format}/${logbookId}`, { method: 'GET' }, token);
    if (!res.ok) {
      const text = await res.text().catch(() => '');
      let detail = `Export selhal (HTTP ${res.status})`;
      try {
        const parsed = text ? JSON.parse(text) : null;
        if (parsed?.detail) detail = String(parsed.detail);
      } catch {}
      throw new ApiError(detail, res.status);
    }
    const disposition = res.headers.get('Content-Disposition') || '';
    const match = disposition.match(/filename="?([^";]+)"?/i);
    const filename = match ? match[1] : `${format === 'gpx' ? 'track' : 'logbook'}_${logbookId}.${format}`;
    return { blob: await res.blob(), filename };
  },
};

// Dashboard API
export const dashboardApi = {
  getStats: (token: string) =>
    apiFetch<{ vessels: number; logbooks: number; entries: number; activeModules: number }>('/dashboard/stats', { token }),
};

// Modules API
export const modulesApi = {
  list: (token: string) => apiFetch('/modules', { token }),
  install: (id: string, token: string) =>
    apiFetch(`/modules/${id}/install`, { method: 'POST', token }),
  activate: (id: string, token: string) =>
    apiFetch(`/modules/${id}/activate`, { method: 'POST', token }),
  deactivate: (id: string, token: string) =>
    apiFetch(`/modules/${id}/deactivate`, { method: 'POST', token }),
};

// Crew API
export const crewApi = {
  list: (vesselId: string, token: string) =>
    apiFetch(`/crew/vessel/${vesselId}`, { token }),
  create: (data: { vessel_id: string; first_name?: string; last_name?: string; nickname?: string; name?: string; role?: string; nationality?: string; passport_number?: string; date_of_birth?: string; include_in_watches?: boolean; include_in_galley?: boolean }, token: string) =>
    apiFetch('/crew', { method: 'POST', body: data, token }),
  update: (id: string, data: Partial<{ first_name: string; last_name: string; nickname: string; name: string; role: string; nationality: string; passport_number: string; date_of_birth: string; include_in_watches: boolean; include_in_galley: boolean }>, token: string) =>
    apiFetch(`/crew/${id}`, { method: 'PUT', body: data, token }),
  delete: (id: string, token: string) =>
    apiFetch(`/crew/${id}`, { method: 'DELETE', token }),
};

// Weather API
export const weatherApi = {
  get: (vesselId: string, token: string) =>
    apiFetch(`/weather/vessel/${vesselId}`, { token }),
};

// Watches API
export const watchesApi = {
  listGroups: (vesselId: string, token: string) =>
    apiFetch(`/watches/vessel/${vesselId}`, { token }),
  createGroup: (data: { vessel_id: string; name: string; member_ids: string[] }, token: string) =>
    apiFetch('/watches/group', { method: 'POST', body: data, token }),
  updateGroup: (groupId: string, data: { name?: string; member_ids?: string[] }, token: string) =>
    apiFetch(`/watches/group/${groupId}`, { method: 'PUT', body: data, token }),
  deleteGroup: (groupId: string, token: string) =>
    apiFetch(`/watches/group/${groupId}`, { method: 'DELETE', token }),
  listSchedules: (logbookId: string, token: string) =>
    apiFetch(`/watches/schedule/${logbookId}`, { token }),
  createSchedule: (data: { logbook_id: string; watch_group_id: string; start_time: string; end_time: string; notes?: string }, token: string) =>
    apiFetch('/watches/schedule', { method: 'POST', body: data, token }),
  updateSchedule: (scheduleId: string, data: { watch_group_id?: string; start_time?: string; end_time?: string; notes?: string }, token: string) =>
    apiFetch(`/watches/schedule/${scheduleId}`, { method: 'PUT', body: data, token }),
  deleteSchedule: (scheduleId: string, token: string) =>
    apiFetch(`/watches/schedule/${scheduleId}`, { method: 'DELETE', token }),
  autoGenerate: (
    data: {
      logbook_id: string;
      started_at: string;
      ended_at: string;
      watch_duration_hours?: number;
      persons_per_watch?: number;
      watch_start_hour?: number;
      watch_start_minute?: number;
      clear_existing?: boolean;
    },
    token: string
  ) => apiFetch('/watches/auto-generate', { method: 'POST', body: data, token }),
};

// Galley API
export const galleyApi = {
  listDuties: (logbookId: string, token: string) =>
    apiFetch(`/galley/schedule/${logbookId}`, { token }),
  createDuty: (data: { logbook_id: string; date: string; cook_id: string; cleaner_id: string; notes?: string }, token: string) =>
    apiFetch('/galley/duty', { method: 'POST', body: data, token }),
  updateDuty: (dutyId: string, data: { date?: string; cook_id?: string; cleaner_id?: string; notes?: string }, token: string) =>
    apiFetch(`/galley/duty/${dutyId}`, { method: 'PUT', body: data, token }),
  deleteDuty: (dutyId: string, token: string) =>
    apiFetch(`/galley/duty/${dutyId}`, { method: 'DELETE', token }),
};

// Cashbox API
export const cashboxApi = {
  listExpenses: (vesselId: string, token: string) =>
    apiFetch(`/cashbox/vessel/${vesselId}`, { token }),
  createExpense: (data: { vessel_id: string; payer_name?: string; category: string; amount: number; currency: string; description: string }, token: string) =>
    apiFetch('/cashbox', { method: 'POST', body: data, token }),
  deleteExpense: (id: string, token: string) =>
    apiFetch(`/cashbox/${id}`, { method: 'DELETE', token }),
};

// Anchoring API
export const anchoringApi = {
  getStatus: (vesselId: string, token: string) =>
    apiFetch(`/anchoring/vessel/${vesselId}/status`, { token }),
  dropAnchor: (data: { vessel_id: string; latitude: number; longitude: number; depth?: number; chain_length?: number; alarm_radius?: number; notes?: string }, token: string) =>
    apiFetch('/anchoring/drop', { method: 'POST', body: data, token }),
  raiseAnchor: (anchorId: string, token: string) =>
    apiFetch(`/anchoring/raise/${anchorId}`, { method: 'POST', token }),
};

// Public API (No tokens required)
export const publicApi = {
  listLogbooks: () => apiFetch<Array<{
    id: string;
    vessel_id: string;
    vessel_name: string;
    title: string;
    voyage_from?: string;
    voyage_to?: string;
    status: string;
    created_at?: string;
  }>>('/logbooks/public/list'),

  getLogbook: (id: string) => apiFetch<{
    id: string;
    vessel_id: string;
    vessel_name: string;
    title: string;
    voyage_from?: string;
    voyage_to?: string;
    status: string;
  }>(`/logbooks/public/${id}`),

  listEntries: (logbookId: string) => apiFetch<Array<Record<string, any>>>(`/entries/public/logbook/${logbookId}`),

  getGpsTrack: (logbookId: string) => apiFetch<Array<Record<string, any>>>(`/gps/public/logbook/${logbookId}`),

  listMedia: (logbookId: string) => apiFetch<MediaItem[]>(`/media/public/logbook/${logbookId}`),
};

// Documents API (AI Attachments & Folders)
export const documentsApi = {
  listDocuments: (logbookId: string, token: string) =>
    apiFetch<Array<{
      id: string;
      logbook_id?: string;
      vessel_id?: string;
      doc_type: string;
      title: string;
      file_path?: string;
      url?: string;
      file_size?: number;
      file_type?: string;
      ai_status: string;
      ai_summary?: string;
      created_at?: string;
    }>>(`/documents/list/${logbookId}`, { token }),

  uploadFile: async (formData: FormData, token?: string) => {
    const res = await fetchWithAuth('/documents/upload', { method: 'POST', body: formData }, token);
    if (!res.ok) {
      const err = await res.json().catch(() => ({ detail: 'Upload failed' }));
      throw new ApiError(err.detail || 'Upload failed', res.status);
    }
    return res.json();
  },

  addPath: (data: { logbook_id?: string; vessel_id?: string; file_path: string; title?: string }, token: string) =>
    apiFetch('/documents/add-path', { method: 'POST', body: data, token }),

  addUrl: (data: { logbook_id?: string; vessel_id?: string; url: string; title?: string }, token: string) =>
    apiFetch('/documents/add-url', { method: 'POST', body: data, token }),

  analyzeDoc: (docId: string, token: string) =>
    apiFetch(`/documents/${docId}/analyze`, { method: 'POST', token }),

  deleteDoc: (docId: string, token: string) =>
    apiFetch(`/documents/${docId}`, { method: 'DELETE', token }),
};


// Live Tracking & SSE API
export interface VesselTrackerConfig {
  vessel_id: string;
  has_token: boolean;
  token_prefix: string | null;
  is_enabled: boolean;
  garmin_kml_url: string | null;
  has_garmin_password: boolean;
  garmin_poll_interval_sec: number;
  last_garmin_poll_at: string | null;
  last_garmin_status: string | null;
  last_point_at: string | null;
  last_source: string | null;
  owntracks_url: string;
  osmand_url: string;
  signalk_url?: string;
  ais_url?: string;
}

export interface AisLiveVessel {
  id: string;
  source: string;
  mmsi: string;
  name?: string | null;
  call_sign?: string | null;
  ship_type?: string | null;
  flag?: string | null;
  length_m?: number | null;
  beam_m?: number | null;
  destination?: string | null;
  latitude: number;
  longitude: number;
  speed?: number | null;
  course?: number | null;
  heading?: number | null;
  distance_nm?: number | null;
  cpa?: number | null;
  tcpa?: number | null;
  is_danger: boolean;
  timestamp?: string | null;
  vessel_id?: string | null;
  public_url?: string | null;
  skipper_handle?: string | null;
}

export interface AisLiveFeed {
  vessel_id: string;
  own_position?: {
    latitude: number;
    longitude: number;
    speed?: number | null;
    course?: number | null;
    timestamp?: string | null;
  } | null;
  ais_targets: AisLiveVessel[];
  fleet_targets: AisLiveVessel[];
  external_targets: AisLiveVessel[];
  danger_count: number;
  external_provider: string;
  external_enabled: boolean;
  attribution: string[];
  updated_at: string;
}

export const aisApi = {
  getLive: (
    vesselId: string,
    token: string,
    params?: { min_lat?: number; min_lon?: number; max_lat?: number; max_lon?: number; include_external?: boolean; max_age_minutes?: number },
  ) => {
    const qs = new URLSearchParams();
    if (params?.min_lat !== undefined) qs.set("min_lat", params.min_lat.toFixed(4));
    if (params?.min_lon !== undefined) qs.set("min_lon", params.min_lon.toFixed(4));
    if (params?.max_lat !== undefined) qs.set("max_lat", params.max_lat.toFixed(4));
    if (params?.max_lon !== undefined) qs.set("max_lon", params.max_lon.toFixed(4));
    if (params?.include_external !== undefined) qs.set("include_external", String(params.include_external));
    if (params?.max_age_minutes !== undefined) qs.set("max_age_minutes", String(params.max_age_minutes));
    const suffix = qs.toString() ? `?${qs.toString()}` : "";
    return apiFetch<AisLiveFeed>(`/ais/live/${vesselId}${suffix}`, { token });
  },
  reportTarget: (
    data: { logbook_id: string; mmsi: string; name?: string; call_sign?: string; ship_type?: string; latitude: number; longitude: number; speed?: number; course?: number; heading?: number },
    token: string,
  ) => apiFetch(`/ais/targets`, { method: "POST", body: data, token }),
  deleteTarget: (targetId: string, token: string) =>
    apiFetch(`/ais/targets/${targetId}`, { method: "DELETE", token }),
};

export interface TrackingStreamPoint {
  id: number;
  vessel_id: string;
  timestamp: string;
  latitude: number;
  longitude: number;
  speed: number | null;
  course: number | null;
  altitude?: number | null;
  source?: string | null;
  terrain?: string | null;
  activity_mode?: string | null;
  water_depth_m?: number | null;
}

export type StreamConnectionState = 'connecting' | 'live' | 'reconnecting' | 'error';

export const trackingApi = {
  getConfig: (vesselId: string, token: string) =>
    apiFetch<VesselTrackerConfig>(`/tracking/vessel/${vesselId}/config`, { token }),

  updateConfig: (
    vesselId: string,
    data: {
      is_enabled?: boolean;
      garmin_kml_url?: string;
      garmin_password?: string;
      clear_garmin_password?: boolean;
      garmin_poll_interval_sec?: number;
    },
    token: string,
  ) =>
    apiFetch<VesselTrackerConfig>(`/tracking/vessel/${vesselId}/config`, {
      method: 'PUT',
      body: data,
      token,
    }),

  rotateToken: (vesselId: string, token: string) =>
    apiFetch<{ token: string; token_prefix: string; config: VesselTrackerConfig }>(
      `/tracking/vessel/${vesselId}/token/rotate`,
      { method: 'POST', token },
    ),

  revokeToken: (vesselId: string, token: string) =>
    apiFetch<{ status: string }>(`/tracking/vessel/${vesselId}/token`, {
      method: 'DELETE',
      token,
    }),

  getTelemetry: (vesselId: string, token: string) =>
    apiFetch<{
      vessel_id: string;
      timestamp: string;
      wind_speed_kn: number | null;
      wind_dir_deg: number | null;
      depth_m: number | null;
      pressure_hpa: number | null;
      temperature_c: number | null;
      engine_hours: number | null;
      fuel_pct: number | null;
      battery_v: number | null;
      source: string | null;
    }>(`/tracking/vessel/${vesselId}/telemetry`, { token }),

  syncGarmin: (vesselId: string, token: string) =>
    apiFetch<{ status: string; parsed: number; created: number; message: string }>(
      `/tracking/vessel/${vesselId}/garmin/sync`,
      { method: 'POST', token },
    ),

  /**
   * Subscribe to authenticated vessel GPS SSE stream using fetch+ReadableStream
   * so the JWT stays in Authorization header (never in URL).
   */
  subscribeVesselStream: (
    vesselId: string,
    handlers: {
      onPoint: (point: TrackingStreamPoint) => void;
      onAisTarget?: (target: AisLiveVessel) => void;
      onStateChange?: (state: StreamConnectionState) => void;
    },
    token?: string,
  ): (() => void) => {
    let closed = false;
    let attempt = 0;
    let abortCtrl: AbortController | null = null;
    let retryTimer: ReturnType<typeof setTimeout> | null = null;

    const scheduleReconnect = () => {
      if (closed) return;
      attempt += 1;
      const delay = Math.min(15000, 2000 * Math.pow(2, Math.min(attempt - 1, 3)));
      handlers.onStateChange?.('reconnecting');
      retryTimer = setTimeout(() => {
        void connect();
      }, delay);
    };

    const parseFrame = (rawFrame: string) => {
      let eventName = 'message';
      const dataLines: string[] = [];
      for (const line of rawFrame.split('\n')) {
        if (!line || line.startsWith(':')) continue;
        if (line.startsWith('event:')) {
          eventName = line.slice(6).trim();
        } else if (line.startsWith('data:')) {
          dataLines.push(line.slice(5).trimStart());
        }
      }
      if (dataLines.length === 0) return;
      const dataStr = dataLines.join('\n');
      if (eventName === 'gps_point') {
        try {
          const parsed = JSON.parse(dataStr) as TrackingStreamPoint;
          if (typeof parsed.latitude === 'number' && typeof parsed.longitude === 'number') {
            handlers.onPoint(parsed);
          }
        } catch {
          // Ignore malformed frame
        }
      } else if (eventName === 'ais_target' && handlers.onAisTarget) {
        try {
          const parsed = JSON.parse(dataStr) as AisLiveVessel;
          if (typeof parsed.latitude === 'number' && typeof parsed.longitude === 'number') {
            handlers.onAisTarget(parsed);
          }
        } catch {
          // Ignore malformed frame
        }
      }
    };

    const connect = async () => {
      if (closed) return;
      abortCtrl = new AbortController();
      handlers.onStateChange?.(attempt === 0 ? 'connecting' : 'reconnecting');

      try {
        const res = await fetchWithAuth(
          `/tracking/stream/vessel/${vesselId}`,
          {
            method: 'GET',
            headers: { Accept: 'text/event-stream' },
            signal: abortCtrl.signal,
          },
          token,
        );

        if (closed) return;
        if (!res.ok || !res.body) {
          if (res.status === 401 || res.status === 403 || res.status === 404) {
            handlers.onStateChange?.('error');
            return;
          }
          scheduleReconnect();
          return;
        }

        attempt = 0;
        handlers.onStateChange?.('live');

        const reader = res.body.getReader();
        const decoder = new TextDecoder();
        let buffer = '';

        while (!closed) {
          const { value, done } = await reader.read();
          if (done) break;
          buffer += decoder.decode(value, { stream: true }).replace(/\r\n/g, '\n');
          let sepIdx = buffer.indexOf('\n\n');
          while (sepIdx !== -1) {
            const frame = buffer.slice(0, sepIdx);
            buffer = buffer.slice(sepIdx + 2);
            parseFrame(frame);
            sepIdx = buffer.indexOf('\n\n');
          }
        }
        if (!closed) {
          scheduleReconnect();
        }
      } catch (err: any) {
        if (closed || err?.name === 'AbortError') return;
        scheduleReconnect();
      }
    };

    void connect();

    return () => {
      closed = true;
      if (retryTimer) clearTimeout(retryTimer);
      abortCtrl?.abort();
    };
  },
};


// Maritime Route Planning API (Milestone 1)
export interface RouteWaypointInput {
  name?: string | null;
  latitude: number;
  longitude: number;
  notes?: string | null;
}

export interface RouteWaypoint extends RouteWaypointInput {
  id: string;
  seq_index: number;
}

export interface RouteLeg {
  from_index: number;
  to_index: number;
  from_name: string;
  to_name: string;
  distance_nm: number;
  bearing_deg: number;
  duration_hours: number;
  eta_utc: string | null;
}

export interface RoutingProvider {
  id: string;
  label: string;
  description: string;
  configured: boolean;
  available: boolean;
  status: string;
  capabilities: {
    land_avoidance?: boolean;
    canals?: boolean;
    shore_buffer?: boolean;
    bathymetry_depth?: boolean;
    weather_polars?: boolean;
  };
}

export interface AutorouteResult {
  engine: string;
  geometry_coordinates: [number, number][];
  total_distance_nm: number;
  estimated_duration_hours: number;
  legs: RouteLeg[];
  land_legs: number[];
  warnings: string[];
  metadata: Record<string, any>;
}

export interface RouteCheckpointWeather {
  label: string;
  latitude: number;
  longitude: number;
  bearing_deg: number;
  wind_speed_kn: number | null;
  wind_gusts_kn: number | null;
  wind_direction: string | null;
  twa_deg: number | null;
  point_of_sail: string;
  wave_height_m: number | null;
  swell_height_m: number | null;
  pressure_hpa: number | null;
  pressure_delta_3h: number | null;
  storm_warning: boolean;
  comfort_score: number | null;
  comfort_label: string | null;
}

export interface RouteAnalysisResult {
  summary: string;
  ai_powered: boolean;
  checkpoints: RouteCheckpointWeather[];
  analyzed_at: string;
}

export interface PlannedRoute {
  id: string;
  vessel_id: string;
  logbook_id: string | null;
  name: string;
  description: string | null;
  status: string;
  is_public: boolean;
  routing_engine: string;
  avg_speed_kn: number;
  min_depth_m: number | null;
  vessel_polar_id: string | null;
  planned_departure_at: string | null;
  total_distance_nm: number;
  estimated_duration_hours: number;
  waypoints: RouteWaypoint[];
  legs: RouteLeg[];
  geometry_coordinates: [number, number][];
  metadata: Record<string, any>;
  created_at: string | null;
  updated_at: string | null;
}

export const routesApi = {
  providers: (token: string) =>
    apiFetch<{ providers: RoutingProvider[] }>('/routes/providers', { token }),

  list: (token: string, params?: { vessel_id?: string; logbook_id?: string }) => {
    const qs = new URLSearchParams();
    if (params?.vessel_id) qs.set('vessel_id', params.vessel_id);
    if (params?.logbook_id) qs.set('logbook_id', params.logbook_id);
    const suffix = qs.toString() ? `?${qs.toString()}` : '';
    return apiFetch<PlannedRoute[]>(`/routes${suffix}`, { token });
  },

  get: (routeId: string, token: string) =>
    apiFetch<PlannedRoute>(`/routes/${routeId}`, { token }),

  create: (
    data: {
      vessel_id: string;
      logbook_id?: string | null;
      name: string;
      description?: string | null;
      status?: string;
      is_public?: boolean;
      routing_engine?: string;
      avg_speed_kn?: number;
      min_depth_m?: number | null;
      vessel_polar_id?: string | null;
      planned_departure_at?: string | null;
      waypoints: RouteWaypointInput[];
      geometry_coordinates?: [number, number][];
      metadata?: Record<string, any>;
    },
    token: string,
  ) => apiFetch<PlannedRoute>('/routes', { method: 'POST', body: data, token }),

  update: (routeId: string, data: Record<string, any>, token: string) =>
    apiFetch<PlannedRoute>(`/routes/${routeId}`, { method: 'PUT', body: data, token }),

  delete: (routeId: string, token: string) =>
    apiFetch<{ status: string }>(`/routes/${routeId}`, { method: 'DELETE', token }),

  autoroute: (
    data: {
      engine: string;
      waypoints: RouteWaypointInput[];
      shore_buffer_nm?: number;
      canals?: boolean;
      avg_speed_kn?: number;
      planned_departure_at?: string | null;
      options?: Record<string, any>;
    },
    token: string,
  ) => apiFetch<AutorouteResult>('/routes/autoroute', { method: 'POST', body: data, token }),

  importGpx: async (file: File, avgSpeedKn: number, token: string) => {
    const fd = new FormData();
    fd.append('file', file);
    fd.append('avg_speed_kn', String(avgSpeedKn));
    const res = await fetchWithAuth('/routes/import-gpx', { method: 'POST', body: fd }, token);
    if (!res.ok) {
      const err = await res.json().catch(() => ({ detail: 'Import GPX selhal' }));
      throw new ApiError(err.detail || 'Import GPX selhal', res.status);
    }
    return res.json() as Promise<{
      name: string;
      waypoints: RouteWaypointInput[];
      legs: RouteLeg[];
      total_distance_nm: number;
      estimated_duration_hours: number;
      downsampled: boolean;
    }>;
  },

  exportGpxBlob: async (routeId: string, token: string): Promise<Blob> => {
    const res = await fetchWithAuth(`/routes/${routeId}/export.gpx`, { method: 'GET' }, token);
    if (!res.ok) {
      throw new ApiError('Export GPX selhal', res.status);
    }
    return res.blob();
  },

  analyze: (routeId: string, token: string, language = 'cs') =>
    apiFetch<RouteAnalysisResult>(`/routes/${routeId}/analyze?language=${encodeURIComponent(language)}`, {
      method: 'POST',
      token,
    }),

  searchPolars: (q: string, token: string, limit = 20) =>
    apiFetch<{ boats: OrcBoat[]; total: number }>(
      `/routes/polars?q=${encodeURIComponent(q)}&limit=${limit}`,
      { token },
    ),

  bestDeparture: (
    data: {
      waypoints: RouteWaypointInput[];
      boat_id?: number | null;
      pace?: number;
      depart_utc?: string | null;
      min_depth_m?: number | null;
      tack_penalty_sec?: number;
      motor_speed_kn?: number;
      motor_wind_kn?: number;
      max_wind_kn?: number;
      max_waves_m?: number;
      offsets_hours?: number[];
    },
    token: string,
  ) => apiFetch<BestDepartureResult>('/routes/best-departure', { method: 'POST', body: data, token }),

  listPublicForLogbook: async (logbookId: string): Promise<PlannedRoute[]> => {
    const res = await fetch(`${API_BASE}/routes/public/logbook/${logbookId}`);
    if (!res.ok) return [];
    return res.json();
  },
};


// Milestone 2: Sailing Weather Router (ORC Polars & Best Departure)
export interface OrcBoat {
  id: number;
  type: string;
  name: string;
  sailnumber: string;
  draft: number;
  length: number;
}

export interface BestDepartureOption {
  offset_hours: number;
  depart_utc?: string;
  arrival_utc?: string;
  duration_hours?: number;
  distance_nm?: number;
  tacks?: number;
  gybes?: number;
  motor_hours?: number;
  wind_min_kn?: number | null;
  wind_max_kn?: number | null;
  comfort_min?: number | null;
  comfort_avg?: number | null;
  comfort_max?: number | null;
  geometry_coordinates?: [number, number][];
  is_fastest?: boolean;
  is_most_comfortable?: boolean;
  error?: string;
}

export interface BestDepartureResult {
  boat: OrcBoat;
  options: BestDepartureOption[];
}

// Public Portal API (Stage 1: /@handle & /@handle/slug)
export interface PortalVoyageSummary {
  id: string;
  title: string;
  slug: string;
  vessel_name: string;
  voyage_from?: string | null;
  voyage_to?: string | null;
  voyage_type?: 'sailing' | 'travel' | string;
  visibility?: 'public' | 'unlisted' | 'private' | string;
  started_at?: string | null;
  ended_at?: string | null;
  sea_distance_nm: number;
  ashore_distance_km: number;
  entries_count: number;
  media_count: number;
  youtube_video_urls?: string[];
  preview_coords: [number, number][];
}

export interface PortalProfile {
  handle: string;
  display_name: string;
  bio?: string | null;
  home_port?: string | null;
  traveler_mode?: 'sailor' | 'traveler' | string;
  social_links?: SocialLinks | null;
  avatar_url?: string | null;
  stats: {
    voyages_count: number;
    total_sea_nm: number;
    total_ashore_km: number;
    entries_count: number;
    media_count: number;
  };
  voyages: PortalVoyageSummary[];
}

export interface PortalVoyageDetail {
  owner: {
    handle: string;
    display_name: string;
    bio?: string | null;
    home_port?: string | null;
    traveler_mode?: 'sailor' | 'traveler' | string;
    social_links?: SocialLinks | null;
    avatar_url?: string | null;
  };
  logbook: {
    id: string;
    vessel_id: string;
    vessel_name: string;
    title: string;
    slug: string;
    voyage_from?: string | null;
    voyage_to?: string | null;
    voyage_type?: 'sailing' | 'travel' | string;
    visibility?: 'public' | 'unlisted' | 'private' | string;
    status: string;
    started_at?: string | null;
    ended_at?: string | null;
    youtube_video_urls?: string[];
  };
  stats: {
    sea_distance_nm: number;
    ashore_distance_km: number;
    entries_count: number;
    media_count: number;
  };
  entries: Array<Record<string, any>>;
  gps_track: Array<Record<string, any>>;
  media: MediaItem[];
  planned_routes: PlannedRoute[];
}

export interface PortalDiscoverResponse {
  creators: Array<{
    handle: string;
    display_name: string;
    bio?: string | null;
    home_port?: string | null;
    traveler_mode?: string;
    avatar_url?: string | null;
    voyages_count?: number;
    total_sea_nm?: number;
    total_ashore_km?: number;
  }>;
  voyages: Array<PortalVoyageSummary & {
    handle?: string;
    owner_handle?: string;
    display_name?: string;
    owner_name?: string;
  }>;
}

async function publicPortalFetch<T>(path: string): Promise<T> {
  const res = await fetch(`${API_BASE}${path}`, { method: 'GET' });
  if (!res.ok) {
    let msg = `API error: ${res.status}`;
    try {
      const err = await res.json();
      if (typeof err?.detail === 'string') msg = err.detail;
    } catch {}
    throw new ApiError(msg, res.status);
  }
  return res.json() as Promise<T>;
}

export const portalApi = {
  discover: () => publicPortalFetch<PortalDiscoverResponse>('/portal/discover'),
  getProfile: (handle: string) =>
    publicPortalFetch<PortalProfile>(`/portal/u/${encodeURIComponent(handle)}`),
  getVoyage: (handle: string, slug: string) =>
    publicPortalFetch<PortalVoyageDetail>(
      `/portal/u/${encodeURIComponent(handle)}/${encodeURIComponent(slug)}`,
    ),
};

// AI Content Studio & MP4 Recap Video API (Stage 2)
export interface SocialDraft {
  id: string;
  logbook_id: string;
  channel: 'facebook' | 'instagram' | 'article' | 'youtube' | 'video_recap' | string;
  title?: string | null;
  body?: string | null;
  hashtags?: string[] | string | null;
  status?: string;
  language?: string;
  video_aspect?: string | null;
  video_duration_s?: number | null;
  video_url?: string | null;
  published_at?: string | null;
  webhook_status?: string | null;
  ai_powered?: boolean;
  created_at?: string | null;
  updated_at?: string | null;
  metadata?: Record<string, any> | null;
}

export const studioApi = {
  listDrafts: (logbookId: string, token: string) =>
    apiFetch<SocialDraft[]>(`/studio/logbook/${logbookId}/drafts`, { token }),

  generate: (
    logbookId: string,
    data: { channel: 'facebook' | 'instagram' | 'article' | 'youtube'; language?: string },
    token: string,
  ) =>
    apiFetch<SocialDraft>(`/studio/logbook/${logbookId}/generate`, {
      method: 'POST',
      body: { channel: data.channel, language: data.language || 'cs' },
      token,
    }),

  updateDraft: (
    draftId: string,
    data: { title?: string; body?: string; hashtags?: string[] | string; status?: string },
    token: string,
  ) => apiFetch<SocialDraft>(`/studio/drafts/${draftId}`, { method: 'PUT', body: data, token }),

  deleteDraft: (draftId: string, token: string) =>
    apiFetch<{ status: string }>(`/studio/drafts/${draftId}`, { method: 'DELETE', token }),

  publishWebhook: (draftId: string, token: string) =>
    apiFetch<SocialDraft>(`/studio/drafts/${draftId}/publish-webhook`, { method: 'POST', token }),

  renderVideo: (
    logbookId: string,
    data: { aspect: '16:9' | '9:16'; slide_duration_s?: number },
    token: string,
  ) =>
    apiFetch<SocialDraft>(`/studio/logbook/${logbookId}/render-video`, {
      method: 'POST',
      body: { aspect: data.aspect, slide_duration_s: data.slide_duration_s ?? 3.0 },
      token,
    }),

  fetchVideoBlobUrl: async (draftId: string, token?: string): Promise<string> => {
    const res = await fetchWithAuth(`/studio/recap/${draftId}/video`, { method: 'GET' }, token);
    if (!res.ok) {
      const text = await res.text().catch(() => '');
      let detail = `Nelze načíst MP4 video (HTTP ${res.status})`;
      try {
        const parsed = text ? JSON.parse(text) : null;
        if (parsed?.detail) detail = String(parsed.detail);
      } catch {}
      throw new ApiError(detail, res.status);
    }
    const blob = await res.blob();
    return URL.createObjectURL(blob);
  },
};

// Polarita Hardware IoT Trackers API (Teltonika Codec 8/8E + Zero-Touch QR Claim)
export interface HardwareTrackerItem {
  id: string;
  imei: string;
  model: string;
  label: string | null;
  owner_id: string | null;
  vessel_id: string | null;
  vessel_name: string | null;
  is_enabled: boolean;
  claimed: boolean;
  last_seen_at: string | null;
  last_latitude: number | null;
  last_longitude: number | null;
  battery_v: number | null;
  backup_battery_v: number | null;
  ignition_on: boolean | null;
  bilge_alarm: boolean | null;
  ble_temp_c: number | null;
  ble_humidity_pct: number | null;
  gsm_signal: number | null;
  satellites: number | null;
  created_at: string | null;
  updated_at: string | null;
}

export interface HardwareTrackerProvisionResult {
  tracker: HardwareTrackerItem;
  claim_code: string;
  qr_payload: string;
}

export const iotApi = {
  list: (token: string, includeAll = false) =>
    apiFetch<HardwareTrackerItem[]>(`/iot/my${includeAll ? '?include_all=true' : ''}`, { token }),

  claim: (data: { imei: string; claim_code: string; vessel_id: string; label?: string }, token: string) =>
    apiFetch<HardwareTrackerItem>('/iot/claim', { method: 'POST', body: data, token }),

  update: (id: string, data: { vessel_id?: string; label?: string; is_enabled?: boolean }, token: string) =>
    apiFetch<HardwareTrackerItem>(`/iot/${id}`, { method: 'PATCH', body: data, token }),

  remove: (id: string, token: string) =>
    apiFetch<{ status: string }>(`/iot/${id}`, { method: 'DELETE', token }),

  provision: (data: { imei: string; model?: string; label?: string }, token: string) =>
    apiFetch<HardwareTrackerProvisionResult>('/iot/admin/provision', { method: 'POST', body: data, token }),
};
