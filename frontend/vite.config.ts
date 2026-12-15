import path from "node:path";
import vue from "@vitejs/plugin-vue";
import autoprefixer from "autoprefixer";
import tailwind from "tailwindcss";
import { defineConfig, loadEnv } from "vite";

export default defineConfig(({ mode }) => {
	const backendUrl = loadEnv(mode, process.cwd(), "").VITE_DEV_BACKEND_URL || "http://localhost:8000";

	return {
		css: {
			postcss: {
				plugins: [tailwind(), autoprefixer()],
			},
		},
		plugins: [vue()],
		resolve: {
			alias: {
				"@": path.resolve(__dirname, "./src"),
			},
		},
		server: {
			// 监听所有网卡，局域网其他设备可直接访问 dev server（跨设备调试）
			host: true,
			// 本地开发把相对路径代理到后端，避免前端写死 localhost
			proxy: {
				"/api": {
					target: backendUrl,
					changeOrigin: true,
					rewrite: (p) => p.replace(/^\/api/, ""),
				},
				"/static": {
					target: backendUrl,
					changeOrigin: true,
				},
				"/ws": {
					target: backendUrl,
					ws: true,
					changeOrigin: true,
					rewrite: (p) => p.replace(/^\/ws/, ""),
				},
			},
		},
	};
});
