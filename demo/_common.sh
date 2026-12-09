# Sourced by the demo scripts: checks CS263_DATA and moves to the repository root.
if [ -z "${CS263_DATA:-}" ]; then
  echo "error: CS263_DATA is not set; export it as the absolute path of the data root" >&2
  exit 1
fi
case "$CS263_DATA" in
  /*) ;;
  *) echo "error: CS263_DATA must be an absolute path (got '$CS263_DATA')" >&2; exit 1 ;;
esac
cd "$(dirname "${BASH_SOURCE[0]}")/.."
