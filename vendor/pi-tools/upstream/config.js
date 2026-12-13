// Loola headless runtime: all executables are provisioned, never downloaded by tools.
import { fileURLToPath } from 'node:url';
export const getBinDir = () => fileURLToPath(new URL('../bin/', import.meta.url));
