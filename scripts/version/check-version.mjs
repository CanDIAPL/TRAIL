import { readVersionFiles } from "./version-files.mjs";

try {
  console.log(`TRAIL version ${readVersionFiles(process.cwd()).version} is synchronized.`);
} catch (error) {
  console.error(`[version] ${error.message}`);
  process.exitCode = 1;
}
