const HOME  = "/home/raphael";
const LUMINA = `${HOME}/LUMINA`;
const VENV  = `${HOME}/ki_pipeline_env_312/bin/python`;
const FS26  = `${HOME}/Sara_Home/HSG/Bachelor/FS 26`;

module.exports = {
  apps: [
    {
      name: "n8n",
      script: `${HOME}/.npm-global/bin/n8n`,
      args: "start",
      env: { N8N_SECURE_COOKIE: "false" },
    },
    {
      name: "upload-server",
      script: `${LUMINA}/upload_server/server.js`,
    },
    {
      name: "LUMINA-OCR",
      script: VENV,
      args: [`${LUMINA}/smart_convert.py`, "--watch"],
      watch: false,
      autorestart: true,
      restart_delay: 30000,
      exp_backoff_restart_delay: 100,
      min_uptime: "30s",
      max_restarts: 20,
      max_memory_restart: "10G",
      kill_signal: "SIGTERM",
      kill_timeout: 10000,
    },
    {
      name: "mc-dashboard",
      script: `${HOME}/minecraft_server/dashboard/server.js`,
      watch: false,
    },
    {
      name: "LUMINA-Whisper",
      script: VENV,
      args: [`${LUMINA}/audio_transcribe.py`, "--watch"],
      watch: false,
      autorestart: true,
      restart_delay: 30000,
      exp_backoff_restart_delay: 100,
      min_uptime: "180s",
      max_restarts: 20,
      max_memory_restart: "10G",
      kill_signal: "SIGTERM",
      kill_timeout: 10000,
      env: { CUDA_VISIBLE_DEVICES: "" },
    },
    {
      name: "HSG-Pipeline",
      script: VENV,
      args: [`${LUMINA}/hsg_pipeline.py`, "--watch"],
      watch: false,
      autorestart: true,
      restart_delay: 10000,
      exp_backoff_restart_delay: 100,
      min_uptime: "10s",
      max_restarts: 10,
      max_memory_restart: "4G",
      kill_signal: "SIGTERM",
      kill_timeout: 10000,
      env: {
        ANTHROPIC_API_KEY: process.env.ANTHROPIC_API_KEY || "",
        FS26_ROOT: FS26,
        VENV_BIN: `${HOME}/ki_pipeline_env_312/bin`,
      },
    },
  ],
};
