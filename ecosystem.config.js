const HOME   = "/home/raphael";
const K_OCR  = `${HOME}/K-OCR`;
const VENV   = `${HOME}/ki_pipeline_env_312/bin/python`;
const VENV_BIN = `${HOME}/ki_pipeline_env_312/bin`;

module.exports = {
  apps: [
    {
      name: "n8n",
      script: `${HOME}/.npm-global/bin/n8n`,
      args: "start",
      env: { N8N_SECURE_COOKIE: "false" },
    },
    {
      name: "K-OCR-upload",
      script: `${K_OCR}/upload_server/server.js`,
      watch: false,
      env: { MODULE_ROOT: K_OCR },
    },
    {
      name: "K-OCR-pdf",
      script: VENV,
      args: [`${K_OCR}/smart_convert.py`, "--watch"],
      watch: false,
      autorestart: true,
      restart_delay: 30000,
      exp_backoff_restart_delay: 100,
      min_uptime: "30s",
      max_restarts: 20,
      max_memory_restart: "10G",
      kill_signal: "SIGTERM",
      kill_timeout: 10000,
      env: { VENV_BIN },
    },
    {
      name: "K-OCR-whisper",
      script: VENV,
      args: [`${K_OCR}/audio_transcribe.py`, "--watch"],
      watch: false,
      autorestart: true,
      restart_delay: 30000,
      exp_backoff_restart_delay: 100,
      min_uptime: "180s",
      max_restarts: 20,
      max_memory_restart: "10G",
      kill_signal: "SIGTERM",
      kill_timeout: 10000,
      env: { CUDA_VISIBLE_DEVICES: "", VENV_BIN },
    },
    {
      name: "mc-dashboard",
      script: `${HOME}/minecraft_server/dashboard/server.js`,
      watch: false,
    },
  ],
};
