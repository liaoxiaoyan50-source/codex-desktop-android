package com.ai.codex;

import org.junit.Test;

import static org.junit.Assert.*;

public final class CodexNetworkProxyParseTest {
    @Test public void acceptsExactAuthoritiesOnly() {
        assertEquals("api.openai.com:443", CodexNetworkProxy.parseConnectAuthority("api.openai.com:443"));
        assertEquals("[::1]:443", CodexNetworkProxy.parseConnectAuthority("[::1]:443"));
    }

    @Test public void rejectsPrefixesPortsAndUserInfoWithoutEchoingTheInput() {
        for (String value : new String[] {null, "", "api.openai.com", "api.openai.com:443/path",
                "api.openai.com:443 ", "api.openai.com:0443", "api.openai.com:65536",
                "api.openai.com:443:1", "user@api.openai.com:443", "api.openai.com:"}) {
            try {
                CodexNetworkProxy.parseConnectAuthority(value);
                fail("invalid authority accepted: " + value);
            } catch (IllegalArgumentException expected) {
                assertFalse(String.valueOf(expected.getMessage()).contains("api.openai.com"));
            }
        }
    }
}
