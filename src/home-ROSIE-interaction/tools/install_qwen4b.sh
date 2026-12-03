#!/usr/bin/env bash
# Download the official Qwen GGUF; do not change prompts, shell startup or running servers.
# Parse the entire installation before waiting on the download.
main() {
    set -euo pipefail

    repo_dir="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd)"
    llama_dir="${ROSIE_LLAMA_DIR:-$repo_dir/external/llama.cpp}"
    model_dir="$llama_dir/models"
    model_name='Qwen3-4B-Q4_K_M.gguf'
    model_path="$model_dir/$model_name"
    # Official Qwen/Qwen3-4B-GGUF LFS pointer, pinned rather than a moving main revision.
    revision='a9a60d009fa7ff9606305047c2bf77ac25dbec49'
    expected_sha='7485fe6f11af29433bc51cab58009521f205840f5b4ae3a32fa7f92e8534fdf5'
    model_url="https://huggingface.co/Qwen/Qwen3-4B-GGUF/resolve/$revision/$model_name"

    for dependency in curl sha256sum flock; do
        command -v "$dependency" >/dev/null || { echo "Missing dependency: $dependency" >&2; exit 1; }
    done
    mkdir -p -- "$model_dir"
    exec 9>"$model_path.lock"
    flock -n 9 || { echo "Another Qwen4B installation is already running for $model_dir." >&2; exit 1; }

    verify_model() {
        local actual
        actual="$(sha256sum -- "$1")"
        [[ "${actual%% *}" == "$expected_sha" ]]
    }

    if [[ -e "$model_path" ]]; then
        if ! verify_model "$model_path"; then
            echo "Existing model has an unexpected SHA-256; preserved without replacement: $model_path" >&2
            exit 1
        fi
    else
        echo "Downloading official Qwen3-4B Q4_K_M (approximately 2.5 GB)."
        # Only publish a complete verified model. Interrupted downloads can resume.
        if [[ ! -f "$model_path.part" ]] || ! verify_model "$model_path.part"; then
            curl --fail --location --show-error --retry 2 --connect-timeout 15 \
                --continue-at - --output "$model_path.part" "$model_url"
        fi
        if ! verify_model "$model_path.part"; then
            echo "SHA-256 mismatch; model NOT installed. Inspect/remove the .part file before retrying." >&2
            exit 1
        fi
        mv -- "$model_path.part" "$model_path"
    fi
    echo "Verified: $model_path"
    echo "Select it in the terminal that starts the Qwen server, after loading the ROS environment:"
    printf 'export ROSIE_QWEN_MODEL=%q\n' "$model_path"
    echo "Restart the existing voice launch to load it. The 1.7B model has been preserved."
}
main "$@"; exit "$?"
