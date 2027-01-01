import atexit
import getpass
import os
import sys
import warnings
from contextlib import closing

from lynx_core import __version__
from lynx_core.active_memory import ActiveMemory
from lynx_core.context_budget import ContextOverflow, TokenCounter, plan_context
from lynx_core.conversation_summarizer import summarize_and_store_current_conversation
from lynx_core.database import LynxDatabase
from lynx_core.memory_retriever import retrieve_relevant_context
from lynx_core.model_response import stream_chat_completion
from lynx_core.model_server import (
    start_llama_server,
    stop_llama_server,
)
from lynx_core.personal_memory import answer_from_memory, confirmation, question, tentative_statement
from lynx_core.semantic_memory import LocalEmbeddings
from lynx_core.profile_storage import ProfileError, ProfileSession, active_session, protect_process
from lynx_core.profiles import ProfileStore
from lynx_core.turn import SYSTEM_PROMPT
from lynx_core.settings import load_settings

# ===== Lynx configuration =====


SUMMARY_RETRIEVAL_LIMIT = 30
SHUTDOWN_SUMMARY_MAX_TOKENS = 250


def ask_model(messages: list[dict[str, str]]) -> str:
    return stream_chat_completion(messages, load_settings()).content


def read_user_input(prompt: str = "\nYou: ") -> str:
    """
    Read user input safely.

    This prevents Lynx from crashing if the terminal sends malformed UTF-8 bytes.
    """

    print(prompt, end="", flush=True)

    raw_input = sys.stdin.buffer.readline()

    if raw_input == b"":
        return "kill"

    return raw_input.decode("utf-8", errors="replace").strip()


def build_messages_for_model(
    memory: ActiveMemory,
    recalled_context: str,
) -> list[dict[str, str]]:
    """
    Build the message list sent to the model.

    Retrieved database memory is inserted only into this temporary message list.
    Active memory remains clean.
    """

    settings = load_settings()
    return plan_context(
        memory.get_messages(),
        settings,
        recalled_context=recalled_context,
        counter=TokenCounter(settings),
    ).messages


def _password(prompt: str) -> str:
    with warnings.catch_warnings():
        warnings.simplefilter("error", getpass.GetPassWarning)
        try:
            return getpass.getpass(prompt)
        except (getpass.GetPassWarning, EOFError):
            raise ProfileError("A private terminal is required for password entry.") from None


def select_profile(store: ProfileStore) -> ProfileSession | None:
    """Resolve only catalog names until a profile has been explicitly unlocked."""
    protection_requested = False
    while True:
        profiles = store.list_profiles()
        for index, profile in enumerate(profiles, 1):
            print(f"{index}. {profile.name}" + ("  [locked]" if profile.protected else ""))
        if store.damaged:
            print("Some profiles have damaged metadata. Restore from a verified backup.")
        if store.has_legacy():
            print("Legacy data found. Use the desktop to adopt it before creating a new profile.")
        choice = read_user_input("Profile number, [c]reate, [g]uest or [q]uit: ").casefold()
        try:
            if choice in {"q", "quit", "kill"}:
                return None
            if choice == "g":
                return store.guest()
            if choice == "c":
                if store.has_legacy():
                    print("Use the desktop to adopt or keep legacy data separately.")
                    continue
                name = read_user_input("Name: ")
                print("An empty password allows anyone to reopen this profile. "
                      "Losing a password permanently loses access. There is no reset or recovery.")
                password = _password("Optional password: ")
                try:
                    if password:
                        protection_requested = True
                        if _password("Confirm password: ") != password:
                            raise ProfileError("Passwords do not match.")
                    elif protection_requested:
                        choice = read_user_input("Type OPEN to create without a password or Enter to cancel: ")
                        if choice != "OPEN":
                            continue
                    profile = store.create(name, password)
                    return store.unlock(profile.identifier, password)
                finally:
                    del password
            if choice.isdecimal() and len(choice) <= 6 and 1 <= int(choice) <= len(profiles):
                profile = profiles[int(choice) - 1]
                return store.unlock(profile.identifier, _password("Password: ") if profile.protected else "")
            print("Select a listed profile or action.")
        except ProfileError as error:
            print(error)


def main() -> None:
    if "--version" in sys.argv[1:]:
        print(f"Lynx {__version__}")
        return
    protect_process()
    atexit.register(stop_llama_server)
    store = ProfileStore()
    try:
        while session := select_profile(store):
            with closing(session), session.bound():
                try:
                    if not run_chat():
                        break
                finally:
                    stop_llama_server()
    except (KeyboardInterrupt, EOFError):
        print("Lynx stopped.")
    except ProfileError as error:
        print(error)
    except Exception as error:
        print(f"Lynx stopped ({type(error).__name__}). Check local settings and storage.")


def run_chat() -> bool:
    db = None
    conversation_id = None

    # Independent transcript for shutdown summarization.
    # This does not depend on active memory, trimming, or database retrieval.
    session_messages_for_summary: list[dict[str, str]] = []

    try:
        start_llama_server()

        memory = ActiveMemory(
            system_prompt=SYSTEM_PROMPT,
            max_messages=max(30, load_settings().context_size // 8),
        )

        db = LynxDatabase()
        conversation_id = db.start_conversation(title="Lynx chat")

        print(f"\nLynx {__version__} controller started.")
        print('Type "kill" to exit or "lock" to return to profiles.')
        print('Type "clear" to clear active memory.')
        print('Type "status" to show active memory status.')

        while True:
            user_input = read_user_input()
            command = user_input.lower()

            if command in {"lock", "switch", "logout"}:
                if sys.stdout.isatty() and os.environ.get("TERM") not in (None, "", "dumb"):
                    # Clear this screen immediately. Scrollback belongs to the terminal.
                    print("\x1b[2J\x1b[H", end="", flush=True)
                return True

            if command == "kill":
                print("Summarizing current conversation before shutdown...")
                print(
                    f"Shutdown summary transcript contains "
                    f"{len(session_messages_for_summary)} messages."
                )

                try:
                    summary = summarize_and_store_current_conversation(
                        db=db,
                        conversation_id=conversation_id,
                        active_messages=session_messages_for_summary,
                        max_summary_tokens=SHUTDOWN_SUMMARY_MAX_TOKENS,
                    )

                    if summary:
                        print("\nConversation summary saved.")
                    else:
                        print("No conversation content to summarize.")

                except Exception as error:
                    print(f"\nWarning: Could not summarize conversation ({type(error).__name__})")

                print("Lynx controller stopped.")
                return False

            if command == "clear":
                memory.clear()
                print("Active memory cleared.")
                continue

            if command == "status":
                print(f"Active memory contains {memory.message_count()} messages.")
                print(
                    f"Shutdown summary transcript contains {len(session_messages_for_summary)} messages."
                )
                print(f"Current conversation ID: {conversation_id}")
                continue

            if not user_input:
                continue

            try:
                # Save user message in all three places:
                # 1. active memory for current-context chat
                # 2. SQLite for permanent raw archive
                # 3. session transcript for shutdown summary
                memory.add_user_message(user_input)
                current_id = db.save_message(conversation_id, "user", user_input)
                session_messages_for_summary.append({"role": "user", "content": user_input})

                settings = load_settings()
                asked = question(user_input)
                confirmed = tentative_statement(user_input)
                if not confirmed and active_session():
                    confirmed = confirmation(user_input, db if settings.memory_top_k else None)
                if confirmed:
                    answer = confirmed
                elif asked:
                    answer = answer_from_memory(
                        db, asked, conversation_id, current_id, settings.memory_top_k,
                    ).answer
                else:
                    recalled_context = retrieve_relevant_context(
                        db=db,
                        user_message=user_input,
                        summary_limit=SUMMARY_RETRIEVAL_LIMIT,
                        current_message_id=current_id,
                        top_k=settings.memory_top_k,
                        semantic=LocalEmbeddings(settings) if settings.semantic_enabled else None,
                    )

                    messages_for_model = build_messages_for_model(
                        memory=memory,
                        recalled_context=recalled_context,
                    )

                    answer = ask_model(messages_for_model)

                    memory.add_assistant_message(answer)
                    session_messages_for_summary.append({"role": "assistant", "content": answer})
                db.save_message(conversation_id, "assistant", answer, recall=not (asked or confirmed))

                print(f"\nLynx: {answer}")

            except ContextOverflow as error:
                db.exclude_from_recall(current_id)
                memory.messages.pop()
                session_messages_for_summary.pop()
                print(f"Context limit. {error}")
            except ConnectionError:
                print("\nError: Could not connect to the Lynx model server.")
            except Exception as error:
                print(f"\nError ({type(error).__name__})")

    finally:
        if db is not None:
            try:
                if conversation_id is not None:
                    db.end_conversation(conversation_id)
            finally:
                db.close()


if __name__ == "__main__":
    main()
