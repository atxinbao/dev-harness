#!/bin/sh
set -eu

SCRIPT_DIR=$(CDPATH='' cd -- "$(dirname -- "$0")" && pwd)
PLUGIN_DIR="${HOME}/.gemini/config/plugins/dev-harness"
AGENTS_SKILLS_DIR="${HOME}/.agents/skills"
LOCAL_BIN_DIR="${HOME}/.local/bin"

mkdir -p "${PLUGIN_DIR}" "${AGENTS_SKILLS_DIR}" "${LOCAL_BIN_DIR}"

cp "${SCRIPT_DIR}/plugin.json" "${PLUGIN_DIR}/plugin.json"
cp "${SCRIPT_DIR}/README.md" "${PLUGIN_DIR}/README.md"

rm -rf "${PLUGIN_DIR}/skills" "${PLUGIN_DIR}/scripts" "${PLUGIN_DIR}/templates"
cp -R "${SCRIPT_DIR}/skills" "${PLUGIN_DIR}/skills"
cp -R "${SCRIPT_DIR}/scripts" "${PLUGIN_DIR}/scripts"
cp -R "${SCRIPT_DIR}/templates" "${PLUGIN_DIR}/templates"

chmod +x "${SCRIPT_DIR}/scripts/dev_harness.py" "${PLUGIN_DIR}/scripts/dev_harness.py"

for skill_name in harness-init harness-run harness-retro; do
  rm -rf "${AGENTS_SKILLS_DIR:?}/${skill_name}"
  ln -s "${PLUGIN_DIR}/skills/${skill_name}" "${AGENTS_SKILLS_DIR}/${skill_name}"
done

ln -sf "${SCRIPT_DIR}/scripts/dev_harness.py" "${LOCAL_BIN_DIR}/dev-harness"

echo "Installed dev-harness plugin -> ${PLUGIN_DIR}"
echo "Linked skills -> ${AGENTS_SKILLS_DIR}/harness-{init,run,retro}"
echo "Linked CLI -> ${LOCAL_BIN_DIR}/dev-harness"
