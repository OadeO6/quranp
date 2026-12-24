// Package version says which Jobline this is.
package version

import "runtime/debug"

// Version is Jobline's own version; its changes are in CHANGELOG.md.
const Version = "0.1.0"

// build is set by the linker when an image is made.
var build string

// Build returns the commit this program was built from, or "unknown".
func Build() string {
	if build != "" {
		return build
	}
	if info, ok := debug.ReadBuildInfo(); ok {
		for _, setting := range info.Settings {
			if setting.Key == "vcs.revision" {
				return setting.Value
			}
		}
	}
	return "unknown"
}
