#!/usr/bin/env bash
# Only this explicit operator-run step invokes real sbatch.
source "$(dirname "${BASH_SOURCE[0]}")/common.sh"
[[ ${2:-} == --submit ]] || die 'Review jobs/*.sh first, then explicitly pass --submit'
verify_files
[[ $(find "$RUN/jobs" -name '*.sh' -type f | wc -l) -eq 8 ]] || die 'Expected exactly eight planned jobs'
command -v sbatch >/dev/null || die 'sbatch is not available'
mkdir "$RUN/submission_started" || die 'Submission already started; inspect jobs.tsv and squeue instead of retrying'
previous=''
for job in "$RUN"/jobs/*.sh; do
  name=$(basename "$job" .sh)
  mkdir "$RUN/scratch/$name"
  if ! response=$(PREVIOUS_JOB="$previous" bash "$job" 2> "$RUN/logs/$name.submit.err"); then
    printf '%s\n' "$response" > "$RUN/logs/$name.submit.out"
    die 'Submission failed; inspect the logs and squeue. Do not blindly retry.'
  fi
  printf '%s\n' "$response" > "$RUN/logs/$name.submit.out"
  id=${response%%;*}
  [[ $id =~ ^[0-9]+$ ]] || die 'Ambiguous submission response; inspect squeue before recovery'
  printf '%s\t%s\n' "$id" "$name" | tee -a "$RUN/jobs.tsv"
  previous=$id
done
echo 'Queued sequentially. If a job fails, later jobs remain dependent; inspect only these test IDs.'
