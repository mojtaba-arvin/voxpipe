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

func TestStaticOperatorGrantProvidesStableActorReference(t *testing.T) {
	const tenant = "11111111-1111-4111-8111-111111111111"
	const actorGrantID = "production-tenant-admin-01"
	token := "static-operator-token"
	digest := sha256.Sum256([]byte(token))
	entry := hex.EncodeToString(digest[:]) + ":" + tenant + ":operations:admin:actor=" + actorGrantID
	auth, err := NewStaticTokenAuthenticator([]string{entry})
	if err != nil { t.Fatalf("valid explicit operator grant rejected: %v", err) }
	principal, err := auth.Authenticate(token)
	if err != nil { t.Fatalf("static operator token rejected: %v", err) }
	if !principal.Allows(scopeOperationsAdmin) || principal.ActorRef == "" || len(principal.ActorRef) != 64 {
		t.Fatalf("static operator principal lacks admin scope or actor reference: %#v", principal)
	}
	if !validActorGrantID(actorGrantID) || validActorGrantID("operator:admin") || validActorGrantID(" ") {
		t.Fatal("static operator grant identifier validation is incorrect")
	}
}
