// Metro configuration. Docs: https://docs.expo.dev/guides/customizing-metro/
const path = require("node:path");
const { getDefaultConfig } = require("expo/metro-config");

const projectRoot = __dirname;
// The API contract/client shared with the web app lives outside this project and is
// linked as "file:../packages/api-client" (a symlink/junction in node_modules).
const sharedApiClient = path.resolve(projectRoot, "../packages/api-client");

const config = getDefaultConfig(projectRoot);

// Watch the shared package so Metro can bundle (and hot-reload) its TypeScript sources.
config.watchFolders = [...new Set([...(config.watchFolders ?? []), sharedApiClient])];
// Resolve every dependency from this app's node_modules, so files inside the shared
// package never pick up a second copy of a library (e.g. React).
config.resolver.nodeModulesPaths = [path.resolve(projectRoot, "node_modules")];

module.exports = config;
