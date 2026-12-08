#!/usr/bin/env bash
set -euo pipefail
PROJECT_ROOT="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$PROJECT_ROOT"
# 固定官方 v1.1.1 的完整提交；不下载模型，不修改系统依赖。
REVISION=1579b02545274244eb159d204218d8dfab37baf0
mkdir -p runtime logs
if [[ -d runtime/llama.cpp/.git ]]; then
  if [[ -n "$(git -C runtime/llama.cpp status --porcelain)" ]]; then
    echo '后端源码有本地修改，拒绝覆盖' >&2; exit 1
  fi
  git -C runtime/llama.cpp fetch --depth 1 origin "$REVISION"
  git -C runtime/llama.cpp checkout --detach "$REVISION"
elif [[ -f runtime/llama.cpp/.source-revision ]]; then
  [[ "$(cat runtime/llama.cpp/.source-revision)" == "$REVISION" ]] || { echo '源码版本不匹配，拒绝覆盖' >&2; exit 1; }
elif [[ -d runtime/llama.cpp ]]; then
  echo '发现未标识的后端目录，拒绝覆盖，请检查目录来源' >&2; exit 1
else
  curl -fL --retry 3 -C - "https://github.com/ggml-org/llama.cpp/archive/$REVISION.tar.gz" -o runtime/llama-source.tar.gz
  echo '4dbb399c78926173db017bf6305c2293193d6701def327ecb886790ec8016862  runtime/llama-source.tar.gz' | sha256sum -c -
  mkdir runtime/llama.cpp
  tar -xzf runtime/llama-source.tar.gz --strip-components=1 -C runtime/llama.cpp
  printf '%s\n' "$REVISION" > runtime/llama.cpp/.source-revision
fi
CUDA_OPTION=OFF
if [[ -x /usr/local/cuda/bin/nvcc ]]; then
  export CUDACXX=/usr/local/cuda/bin/nvcc
  CUDA_OPTION=ON
fi
cmake -S runtime/llama.cpp -B runtime/llama.cpp/build -DGGML_CUDA="$CUDA_OPTION" -DCMAKE_CUDA_ARCHITECTURES=89 -DLLAMA_BUILD_COMMIT="$REVISION" -DLLAMA_CURL=OFF -DLLAMA_BUILD_TESTS=OFF -DLLAMA_BUILD_EXAMPLES=OFF -DCMAKE_BUILD_TYPE=Release
cmake --build runtime/llama.cpp/build --config Release --target llama-server -j "${BUILD_JOBS:-4}"
runtime/llama.cpp/build/bin/llama-server --version
