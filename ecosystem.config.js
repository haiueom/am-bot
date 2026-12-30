// Example PM2 config for am-bot deployed with dploy.
// Copy to <deploy-directory>/shared/ecosystem.config.js on the server and
// replace <site-user> and <domain>.
module.exports = {
  apps: [
    {
      name: 'am-bot',
      cwd: '/home/<site-user>/htdocs/<domain>/current',
      script: '/home/<site-user>/htdocs/<domain>/current/.venv/bin/python',
      args: 'bot.py',
      interpreter: 'none',
      autorestart: true,
      restart_delay: 3000,
      kill_timeout: 15000,
      time: true,
      env: {
        HOME: '/home/<site-user>',
        PYTHONUNBUFFERED: '1',
        PYTHONUTF8: '1',
        PATH: '/home/<site-user>/.local/bin:/usr/local/bin:/usr/bin:/bin',
      },
    },
  ],
};
