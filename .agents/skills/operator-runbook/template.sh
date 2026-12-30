#!/usr/bin/env bash
set -Eeuo pipefail
IFS=$'\n\t'
umask 077

export PAGER=cat
export GIT_PAGER=cat
export SYSTEMD_PAGER=cat
export SYSTEMD_LESS=FRX

# Replace these with absolute paths from the production machine. The production
# checkout is deliberately not inferred from this script's location.
REPO_ROOT="/absolute/path/to/production/checkout"
TARGET_UNIT="example.service"
REMOTE="origin"
if (( EUID == 0 )) && [[ -n ${SUDO_USER:-} ]]; then
    ORIGINAL_HOME=$(getent passwd "$SUDO_USER" | cut -d: -f6)
else
    ORIGINAL_HOME=${HOME:?HOME is required}
fi
[[ -n "$ORIGINAL_HOME" ]] || { printf 'could not resolve original user home\n' >&2; exit 1; }
LOG_FILE="${RUNBOOK_LOG_FILE:-$ORIGINAL_HOME/.local/state/operator-runbook/run.log}"

DRY_RUN=0
FROM_STEP=1
PHASE_STATUS=0
if [[ -z ${RUNBOOK_SCRIPT_PATH:-} ]]; then
    RUNBOOK_SCRIPT_PATH="$(cd -- "$(dirname -- "$0")" && pwd -P)/$(basename -- "$0")"
fi

declare -a STEP_NAMES=()
declare -a STEP_CHECKS=()
declare -a STEP_APPLIES=()
declare -a STEP_VERIFIERS=()

step() {
    if (( $# != 4 )); then
        printf 'step requires NAME CHECK APPLY VERIFY\n' >&2
        return 2
    fi
    STEP_NAMES+=("$1")
    STEP_CHECKS+=("$2")
    STEP_APPLIES+=("$3")
    STEP_VERIFIERS+=("$4")
}

run_as_original_user() {
    if (( EUID == 0 )); then
        [[ -n ${SUDO_USER:-} ]] || {
            printf 'refusing to create files as root without SUDO_USER\n' >&2
            return 1
        }
        command -v sudo >/dev/null 2>&1 || {
            printf 'sudo is required to restore the original user environment\n' >&2
            return 1
        }
        local command_line
        command_line=$(printf '%q ' "$@")
        sudo -H -u "$SUDO_USER" -- bash -ic \
            "export PAGER=cat GIT_PAGER=cat SYSTEMD_PAGER=cat; $command_line"
        return
    fi
    "$@"
}

confirm_irreversible() {
    local prompt=${1:?confirmation prompt is required}
    local answer
    if (( DRY_RUN )); then
        printf '[dry-run] would ask: %s\n' "$prompt"
        return 0
    fi
    [[ -t 0 ]] || {
        printf 'An interactive confirmation is required: %s\n' "$prompt" >&2
        return 1
    }
    printf '%s Type y or yes to continue: ' "$prompt" >&2
    IFS= read -r answer
    [[ "$answer" == y || "$answer" == Y || "$answer" == yes || "$answer" == YES ]]
}

run_mutation() {
    local step_name=${1:?mutation step name is required}
    shift
    (( $# > 0 )) || {
        printf 'run_mutation requires a command\n' >&2
        return 2
    }

    if (( DRY_RUN )); then
        printf '[dry-run] %-24s command=%s\n' "$step_name" "$1"
        return 0
    fi

    [[ "$LOG_FILE" = /* ]] || {
        printf 'LOG_FILE must be absolute\n' >&2
        return 1
    }
    local safe_step
    safe_step=$(printf '%s' "$step_name" | tr -c 'A-Za-z0-9_.-' '_')
    run_as_original_user env \
        RUNBOOK_LOG_FILE="$LOG_FILE" \
        RUNBOOK_LOG_LINE="$safe_step" \
        bash -c 'mkdir -p -- "$(dirname -- "$RUNBOOK_LOG_FILE")"; printf "%s\\n" "$RUNBOOK_LOG_LINE" >> "$RUNBOOK_LOG_FILE"'

    [[ $1 != systemctl ]] || refuse_oneshot_interrupt "${@:2}"
    "$@"
}

refuse_oneshot_interrupt() {
    local argument verb='' unit
    local -a units=()
    for argument in "$@"; do
        case "$argument" in
            -*) ;;
            *) if [[ -z $verb ]]; then verb=$argument; else units+=("$argument"); fi ;;
        esac
    done
    case "$verb" in
        stop|kill|restart|try-restart|reload-or-restart|try-reload-or-restart|condrestart|force-reload) ;;
        *) return 0 ;;
    esac
    for unit in "${units[@]}"; do
        [[ $(systemctl show --property=Type --value -- "$unit") != oneshot ]] || {
            printf 'refusing to %s oneshot unit %s; it may be running a live pass\n' "$verb" "$unit" >&2
            return 1
        }
    done
}

# set -e is ignored inside functions called from if, && or ||. Run each phase
# in a subshell with set -e so the first failing command fails the phase.
run_phase() {
    set +e
    (set -e; "$1")
    PHASE_STATUS=$?
    set -e
}

print_resume() {
    local step_number=$1
    printf 'Resume with: sudo -- %q --from-step %d\n' "$RUNBOOK_SCRIPT_PATH" "$step_number" >&2
}

runbook_main() {
    local option
    while (( $# > 0 )); do
        option=$1
        shift
        case "$option" in
            --dry-run) DRY_RUN=1 ;;
            --from-step)
                (( $# > 0 )) || { printf '%s requires a number\n' "$option" >&2; return 2; }
                FROM_STEP=$1
                shift
                [[ "$FROM_STEP" =~ ^[1-9][0-9]*$ ]] || {
                    printf '%s requires a positive integer\n' '--from-step' >&2
                    return 2
                }
                ;;
            --list)
                local index
                for index in "${!STEP_NAMES[@]}"; do
                    printf '%d\t%s\n' "$((index + 1))" "${STEP_NAMES[index]}"
                done
                return 0
                ;;
            --help|-h)
                printf 'Usage: %s [--dry-run] [--from-step N] [--list]\n' "$RUNBOOK_SCRIPT_PATH"
                return 0
                ;;
            *) printf 'unknown option: %s\n' "$option" >&2; return 2 ;;
        esac
    done

    (( ${#STEP_NAMES[@]} > 0 )) || {
        printf 'runbook has no steps\n' >&2
        return 1
    }
    (( FROM_STEP <= ${#STEP_NAMES[@]} )) || {
        printf '--from-step %d is past the final step\n' "$FROM_STEP" >&2
        return 2
    }

    local first_index=$((FROM_STEP - 1))
    local index name
    if (( DRY_RUN )); then
        printf 'Unprivileged dry run from step %d\n' "$FROM_STEP"
    else
        printf 'Run from step %d\n' "$FROM_STEP"
    fi

    for ((index = 0; index < first_index; index++)); do
        name=${STEP_NAMES[index]}
        printf '[verify-done] %s\n' "$name"
        run_phase "${STEP_VERIFIERS[index]}"
        if (( PHASE_STATUS != 0 )); then
            printf 'step %d (%s) is not verified complete\n' "$((index + 1))" "$name" >&2
            print_resume "$((index + 1))"
            return 1
        fi
    done

    printf 'Checking all preconditions before the first mutation...\n'
    for ((index = first_index; index < ${#STEP_NAMES[@]}; index++)); do
        name=${STEP_NAMES[index]}
        printf '[check] %s\n' "$name"
        run_phase "${STEP_CHECKS[index]}"
        if (( PHASE_STATUS != 0 )); then
            printf 'preconditions failed at step %d (%s)\n' "$((index + 1))" "$name" >&2
            print_resume "$((index + 1))"
            return 1
        fi
    done

    for ((index = first_index; index < ${#STEP_NAMES[@]}; index++)); do
        name=${STEP_NAMES[index]}
        printf '[apply] %s\n' "$name"
        run_phase "${STEP_APPLIES[index]}"
        if (( PHASE_STATUS != 0 )); then
            printf 'apply failed at step %d (%s)\n' "$((index + 1))" "$name" >&2
            print_resume "$((index + 1))"
            return 1
        fi
        printf '[verify] %s\n' "$name"
        run_phase "${STEP_VERIFIERS[index]}"
        if (( PHASE_STATUS != 0 )); then
            printf 'verification failed at step %d (%s)\n' "$((index + 1))" "$name" >&2
            print_resume "$((index + 1))"
            return 1
        fi
    done

    if (( DRY_RUN )); then
        printf '\nDry run complete. Handoff command:\n'
        printf 'sudo -- %q' "$RUNBOOK_SCRIPT_PATH"
        (( FROM_STEP > 1 )) && printf ' --from-step %d' "$FROM_STEP"
        printf '\n\nDry-run limits:\n'
        printf '%s\n' '- Root-only paths and permissions were not proven.'
        printf '%s\n' '- Interactive confirmations were not answered.'
        printf '%s\n' '- External services and production state were not changed.'
    else
        printf 'Runbook completed successfully. Log: %s\n' "$LOG_FILE"
        # Only scripts written to a throwaway directory delete themselves.
        if [[ $RUNBOOK_SCRIPT_PATH == */operator-runbooks/* ]]; then
            run_mutation cleanup rm -f -- "$RUNBOOK_SCRIPT_PATH"
            printf 'Removed %s\n' "$RUNBOOK_SCRIPT_PATH"
        fi
    fi
}

check_facts() {
    [[ "$REPO_ROOT" = /* ]] || { printf 'REPO_ROOT must be absolute\n' >&2; return 1; }
    [[ "$LOG_FILE" = /* ]] || { printf 'LOG_FILE must be absolute\n' >&2; return 1; }
    if (( EUID == 0 )) && [[ -z ${SUDO_USER:-} ]]; then
        printf 'run through sudo so the original user can own the log\n' >&2
        return 1
    fi
    command -v git >/dev/null 2>&1 || { printf 'git is required\n' >&2; return 1; }
    git --version >/dev/null
}

apply_facts() {
    run_mutation preflight ':'
}

verify_facts() {
    printf '%s\n' '[read-only] facts recorded; no production state changed'
}

check_fetch() {
    [[ "$REMOTE" =~ ^[A-Za-z0-9_.-]+$ ]] || { printf 'invalid remote name\n' >&2; return 1; }
    command -v git >/dev/null 2>&1
}

apply_fetch() {
    run_mutation fetch run_as_original_user git -C "$REPO_ROOT" fetch --prune "$REMOTE"
}

verify_fetch() {
    if (( DRY_RUN )); then
        printf '%s\n' '[dry-run] fetch verification skipped; no fetch was executed'
    else
        run_as_original_user git -C "$REPO_ROOT" status --short
    fi
}

check_service() {
    [[ "$TARGET_UNIT" =~ ^[A-Za-z0-9_.@:-]+\.service$ ]] || {
        printf 'TARGET_UNIT must name a service unit\n' >&2
        return 1
    }
    command -v systemctl >/dev/null 2>&1
}

apply_service() {
    run_mutation service-reload systemctl daemon-reload
}

verify_service() {
    if (( DRY_RUN )); then
        printf '%s\n' '[dry-run] service verification skipped; no daemon reload was executed'
    else
        SYSTEMD_PAGER=cat systemctl is-active --quiet -- "$TARGET_UNIT"
    fi
}

register_example_steps() {
    step preflight check_facts apply_facts verify_facts
    step fetch check_fetch apply_fetch verify_fetch
    step service check_service apply_service verify_service
}

if [[ "${BASH_SOURCE[0]}" == "$0" ]]; then
    register_example_steps
    runbook_main "$@"
fi
