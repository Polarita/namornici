// Next handles Link/router paths; browser fetch/location need the explicit base.
export const BASE_PATH = process.env.NEXT_PUBLIC_BASE_PATH || '';
export const appPath = (path: string) => `${BASE_PATH}${path}`;
export const API_BASE = appPath('/api/v1');
