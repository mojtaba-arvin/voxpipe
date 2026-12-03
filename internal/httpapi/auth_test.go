package httpapi

import (
	"crypto/sha256"
	"encoding/hex"
	"testing"
)

func TestStaticTokenAuthenticatorCannotGrantTenantAdminScope(t *testing.T) {
	digest := sha256.Sum256([]byte("static-operator-token"))
	entry := hex.EncodeToString(digest[:]) + ":11111111-1111-4111-8111-111111111111:operations:admin"
	if _, err := NewStaticTokenAuthenticator([]string{entry}); err == nil {
		t.Fatal("static token configuration must not grant operations:admin")
	}
}
