"use client";

import { useCallback, useEffect, useRef, useState } from "react";

export type VoiceStatus =
  | "idle"
  | "listening"
  | "processing"
  | "speaking"
  | "error";

interface QueuedUtterance {
  id: string;
  text: string;
  force?: boolean;
}

interface UseVoiceReceptionistOptions {
  isProcessing: boolean;
  onFinalTranscript: (transcript: string) => void;
}

export interface UseVoiceReceptionistResult {
  recognitionSupported: boolean;
  synthesisSupported: boolean;
  selectedVoiceName: string | null;
  noEnglishVoiceWarning: boolean;
  isListening: boolean;
  isSpeaking: boolean;
  isMuted: boolean;
  interimTranscript: string;
  voiceError: string | null;
  status: VoiceStatus;
  startListening: () => void;
  stopListening: () => void;
  stopSpeaking: () => void;
  toggleMute: () => void;
  speakResponse: (id: string, text: string, force?: boolean) => void;
  clearVoiceError: () => void;
  resetSpeechState: () => void;
}

const PREFERRED_VOICE_KEYWORDS = [
  "natural",
  "google us english",
  "aria",
  "jenny",
  "guy",
  "samantha",
  "karen",
  "daniel",
  "microsoft",
  "enhanced",
];

function selectBestEnglishVoice(
  voices: SpeechSynthesisVoice[]
): { voice: SpeechSynthesisVoice | null; hasEnglish: boolean } {
  if (voices.length === 0) {
    return { voice: null, hasEnglish: true };
  }

  const enUsVoices = voices.filter(
    (v) => v.lang.toLowerCase() === "en-us" || v.lang.toLowerCase().startsWith("en-us")
  );
  const enAnyVoices = voices.filter((v) =>
    v.lang.toLowerCase().startsWith("en")
  );

  const candidates = enUsVoices.length > 0 ? enUsVoices : enAnyVoices;
  if (candidates.length === 0) {
    return { voice: null, hasEnglish: false };
  }

  const ranked = [...candidates].sort((a, b) => {
    const aName = a.name.toLowerCase();
    const bName = b.name.toLowerCase();
    const aScore = PREFERRED_VOICE_KEYWORDS.reduce(
      (acc, kw, idx) => (aName.includes(kw) ? acc + (20 - idx) : acc),
      a.localService ? 1 : 0
    );
    const bScore = PREFERRED_VOICE_KEYWORDS.reduce(
      (acc, kw, idx) => (bName.includes(kw) ? acc + (20 - idx) : acc),
      b.localService ? 1 : 0
    );
    return bScore - aScore;
  });

  return { voice: ranked[0] ?? null, hasEnglish: true };
}

function mapRecognitionError(errorCode: string): string | null {
  switch (errorCode) {
    case "aborted":
      return null;
    case "not-allowed":
    case "service-not-allowed":
      return "Microphone permission was denied. Please allow microphone access in your browser settings or use the text input below.";
    case "audio-capture":
      return "No microphone was detected or it is unavailable. Please connect a microphone or use text input.";
    case "no-speech":
      return "No speech was detected. Please click the microphone and speak clearly, or type your message.";
    case "network":
      return "Speech recognition experienced a network error. Please check your connection and try again, or use text input.";
    case "language-not-supported":
      return "English (en-US) speech recognition is not supported on this device. Please use text input.";
    default:
      return "Voice recognition stopped unexpectedly. Please try again or continue using text input.";
  }
}

export function useVoiceReceptionist({
  isProcessing,
  onFinalTranscript,
}: UseVoiceReceptionistOptions): UseVoiceReceptionistResult {
  const [recognitionSupported, setRecognitionSupported] = useState(false);
  const [synthesisSupported, setSynthesisSupported] = useState(false);
  const [selectedVoiceName, setSelectedVoiceName] = useState<string | null>(null);
  const [noEnglishVoiceWarning, setNoEnglishVoiceWarning] = useState(false);
  const [isListening, setIsListening] = useState(false);
  const [isSpeaking, setIsSpeaking] = useState(false);
  const [isMuted, setIsMuted] = useState(false);
  const [interimTranscript, setInterimTranscript] = useState("");
  const [voiceError, setVoiceError] = useState<string | null>(null);

  const recognitionRef = useRef<BrowserSpeechRecognition | null>(null);
  const isListeningRef = useRef(false);
  const isMutedRef = useRef(false);
  const isSpeakingRef = useRef(false);
  const mountedRef = useRef(true);
  const finalTranscriptRef = useRef("");
  const submittedForTurnRef = useRef(false);
  const errorOccurredRef = useRef(false);
  const selectedVoiceRef = useRef<SpeechSynthesisVoice | null>(null);
  const spokenIdsRef = useRef<Set<string>>(new Set());
  const speechQueueRef = useRef<QueuedUtterance[]>([]);
  const onFinalTranscriptRef = useRef(onFinalTranscript);

  useEffect(() => {
    onFinalTranscriptRef.current = onFinalTranscript;
  }, [onFinalTranscript]);

  useEffect(() => {
    isMutedRef.current = isMuted;
  }, [isMuted]);

  const loadVoices = useCallback(() => {
    if (typeof window === "undefined" || !("speechSynthesis" in window)) {
      return;
    }
    const voices = window.speechSynthesis.getVoices();
    const { voice, hasEnglish } = selectBestEnglishVoice(voices);
    selectedVoiceRef.current = voice;
    if (mountedRef.current) {
      setSelectedVoiceName(voice?.name ?? null);
      setNoEnglishVoiceWarning(voices.length > 0 && !hasEnglish);
    }
  }, []);

  const stopSpeaking = useCallback(() => {
    speechQueueRef.current = [];
    if (typeof window !== "undefined" && "speechSynthesis" in window) {
      try {
        window.speechSynthesis.cancel();
      } catch {
        // Ignore cancel errors when synthesis engine is idle or unavailable.
      }
    }
    isSpeakingRef.current = false;
    if (mountedRef.current) {
      setIsSpeaking(false);
    }
  }, []);

  const pumpSpeechQueue = useCallback(() => {
    if (
      typeof window === "undefined" ||
      !("speechSynthesis" in window) ||
      isSpeakingRef.current ||
      speechQueueRef.current.length === 0
    ) {
      return;
    }

    const next = speechQueueRef.current.shift();
    if (!next) {
      return;
    }

    const cleaned = next.text.trim();
    if (!cleaned || (isMutedRef.current && !next.force)) {
      pumpSpeechQueue();
      return;
    }

    try {
      const utterance = new SpeechSynthesisUtterance(cleaned);
      utterance.lang = "en-US";
      utterance.rate = 0.98;
      utterance.pitch = 1.0;
      utterance.volume = 1.0;

      if (selectedVoiceRef.current) {
        utterance.voice = selectedVoiceRef.current;
      }

      utterance.onstart = () => {
        isSpeakingRef.current = true;
        if (mountedRef.current) {
          setIsSpeaking(true);
        }
      };

      utterance.onend = () => {
        isSpeakingRef.current = false;
        if (mountedRef.current) {
          setIsSpeaking(false);
        }
        pumpSpeechQueue();
      };

      utterance.onerror = (event: SpeechSynthesisErrorEvent) => {
        isSpeakingRef.current = false;
        if (mountedRef.current) {
          setIsSpeaking(false);
          if (event.error !== "canceled" && event.error !== "interrupted") {
            setVoiceError(
              "Unable to play the spoken response right now. You can continue reading and chatting below."
            );
          }
        }
        pumpSpeechQueue();
      };

      isSpeakingRef.current = true;
      if (mountedRef.current) {
        setIsSpeaking(true);
      }
      window.speechSynthesis.speak(utterance);
    } catch {
      isSpeakingRef.current = false;
      if (mountedRef.current) {
        setIsSpeaking(false);
        setVoiceError(
          "Speech playback is unavailable in this browser. Responses remain visible as text."
        );
      }
    }
  }, []);

  const speakResponse = useCallback(
    (id: string, text: string, force = false) => {
      if (typeof window === "undefined" || !("speechSynthesis" in window)) {
        return;
      }
      const cleaned = text.trim();
      if (!cleaned) {
        return;
      }
      if (!force) {
        if (isMutedRef.current) {
          return;
        }
        if (spokenIdsRef.current.has(id)) {
          return;
        }
        spokenIdsRef.current.add(id);
      } else {
        // Explicit replay interrupts anything currently playing.
        stopSpeaking();
      }

      speechQueueRef.current.push({ id, text: cleaned, force });
      pumpSpeechQueue();
    },
    [pumpSpeechQueue, stopSpeaking]
  );

  const stopListening = useCallback(() => {
    const recognition = recognitionRef.current;
    if (recognition) {
      try {
        recognition.stop();
      } catch {
        // Ignore stop errors if recognition has already ended.
      }
    }
    isListeningRef.current = false;
    if (mountedRef.current) {
      setIsListening(false);
    }
  }, []);

  const startListening = useCallback(() => {
    if (typeof window === "undefined") {
      return;
    }

    const SpeechRecognitionCtor =
      window.SpeechRecognition ?? window.webkitSpeechRecognition;
    if (!SpeechRecognitionCtor) {
      setVoiceError(
        "Speech recognition is not supported in this browser. Please use Google Chrome or Edge for voice, or continue with text input below."
      );
      return;
    }

    // Prevent starting a second recognition session while one is active.
    if (isListeningRef.current) {
      return;
    }

    // Interrupt any active spoken response when the guest begins speaking.
    stopSpeaking();

    setVoiceError(null);
    setInterimTranscript("");
    finalTranscriptRef.current = "";
    submittedForTurnRef.current = false;
    errorOccurredRef.current = false;

    const recognition = new SpeechRecognitionCtor();
    recognition.lang = "en-US";
    recognition.continuous = false;
    recognition.interimResults = true;
    recognition.maxAlternatives = 1;
    recognitionRef.current = recognition;

    recognition.onstart = () => {
      isListeningRef.current = true;
      if (mountedRef.current) {
        setIsListening(true);
        setVoiceError(null);
      }
    };

    recognition.onresult = (event: SpeechRecognitionEvent) => {
      let interim = "";
      let finalText = finalTranscriptRef.current;

      for (let i = event.resultIndex; i < event.results.length; i += 1) {
        const result = event.results[i];
        const transcript = result[0]?.transcript ?? "";
        if (result.isFinal) {
          finalText = `${finalText} ${transcript}`.trim();
        } else {
          interim = `${interim} ${transcript}`.trim();
        }
      }

      finalTranscriptRef.current = finalText;
      if (mountedRef.current) {
        setInterimTranscript(interim || finalText);
      }
    };

    recognition.onerror = (event: SpeechRecognitionErrorEvent) => {
      errorOccurredRef.current = true;
      const friendlyMessage = mapRecognitionError(event.error);
      isListeningRef.current = false;
      if (mountedRef.current) {
        setIsListening(false);
        setInterimTranscript("");
        if (friendlyMessage) {
          setVoiceError(friendlyMessage);
        }
      }
    };

    recognition.onend = () => {
      isListeningRef.current = false;
      if (recognitionRef.current === recognition) {
        recognitionRef.current = null;
      }

      const finalText = finalTranscriptRef.current.trim();
      finalTranscriptRef.current = "";

      if (mountedRef.current) {
        setIsListening(false);
        setInterimTranscript("");
      }

      if (!submittedForTurnRef.current && finalText) {
        submittedForTurnRef.current = true;
        onFinalTranscriptRef.current(finalText);
      } else if (
        !submittedForTurnRef.current &&
        !errorOccurredRef.current &&
        mountedRef.current
      ) {
        setVoiceError(
          "No speech was captured before listening ended. Click the microphone to try again, or use text input."
        );
      }
    };

    try {
      recognition.start();
    } catch {
      recognitionRef.current = null;
      isListeningRef.current = false;
      if (mountedRef.current) {
        setIsListening(false);
        setVoiceError(
          "Unable to start microphone listening. Please ensure no other tab is using the microphone and try again."
        );
      }
    }
  }, [stopSpeaking]);

  const toggleMute = useCallback(() => {
    setIsMuted((prev) => {
      const next = !prev;
      isMutedRef.current = next;
      if (next) {
        stopSpeaking();
      }
      return next;
    });
  }, [stopSpeaking]);

  const clearVoiceError = useCallback(() => {
    setVoiceError(null);
  }, []);

  const resetSpeechState = useCallback(() => {
    stopListening();
    stopSpeaking();
    spokenIdsRef.current.clear();
    setInterimTranscript("");
    setVoiceError(null);
  }, [stopListening, stopSpeaking]);

  useEffect(() => {
    mountedRef.current = true;
    const hasRecognition = Boolean(
      typeof window !== "undefined" &&
        (window.SpeechRecognition ?? window.webkitSpeechRecognition)
    );
    const hasSynthesis = Boolean(
      typeof window !== "undefined" && "speechSynthesis" in window
    );

    setRecognitionSupported(hasRecognition);
    setSynthesisSupported(hasSynthesis);

    if (hasSynthesis) {
      loadVoices();
      window.speechSynthesis.addEventListener?.("voiceschanged", loadVoices);
    }

    return () => {
      mountedRef.current = false;
      const recognition = recognitionRef.current;
      if (recognition) {
        recognition.onstart = null;
        recognition.onresult = null;
        recognition.onerror = null;
        recognition.onend = null;
        try {
          recognition.abort();
        } catch {
          // Ignore cleanup errors.
        }
        recognitionRef.current = null;
      }
      if (typeof window !== "undefined" && "speechSynthesis" in window) {
        window.speechSynthesis.removeEventListener?.(
          "voiceschanged",
          loadVoices
        );
        try {
          window.speechSynthesis.cancel();
        } catch {
          // Ignore cleanup errors.
        }
      }
    };
  }, [loadVoices]);

  let status: VoiceStatus = "idle";
  if (isListening) {
    status = "listening";
  } else if (isProcessing) {
    status = "processing";
  } else if (isSpeaking) {
    status = "speaking";
  } else if (voiceError) {
    status = "error";
  }

  return {
    recognitionSupported,
    synthesisSupported,
    selectedVoiceName,
    noEnglishVoiceWarning,
    isListening,
    isSpeaking,
    isMuted,
    interimTranscript,
    voiceError,
    status,
    startListening,
    stopListening,
    stopSpeaking,
    toggleMute,
    speakResponse,
    clearVoiceError,
    resetSpeechState,
  };
}
