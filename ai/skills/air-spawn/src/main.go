// air-new starts a new terminal Claude session in JetBrains Air through the
// IDE's local launch socket (~/.local/share/JetBrains/air/launch/<pid>.json).
//
// It is a native binary on purpose: Air stores a permanent "Allow" only for
// non-interpreter clients without file arguments, keyed by the binary hash.
// Rebuilding the binary changes the hash, so Air asks once more.
//
// Usage:
//
//	air-new [-t title] [-m model] [-e effort] [-C dir] [-target id] prompt...
//	echo "prompt" | air-new [-t title]
//	air-new -targets            # list agents/models for the project
package main

import (
	"bufio"
	"encoding/json"
	"flag"
	"fmt"
	"io"
	"net"
	"os"
	"path/filepath"
	"strings"
	"syscall"
	"time"
)

type instance struct {
	Pid    int    `json:"pid"`
	Socket string `json:"socket"`
}

func main() {
	title := flag.String("t", "", "session title")
	model := flag.String("m", "", "model id")
	effort := flag.String("e", "", "effort")
	dir := flag.String("C", "", "project directory (default: current directory)")
	target := flag.String("target", "terminal.claude", "launchTargetId")
	surface := flag.String("surface", "terminal", "interactionSurfaceId")
	listTargets := flag.Bool("targets", false, "list launch targets and exit")
	flag.Parse()

	cwd := *dir
	if cwd == "" {
		cwd, _ = os.Getwd()
	}
	cwd, _ = filepath.Abs(cwd)

	sock, project := pickInstance(cwd)

	if *listTargets {
		fmt.Println(call(sock, map[string]any{"v": 1, "method": "targets", "project": project}))
		return
	}

	prompt := strings.TrimSpace(strings.Join(flag.Args(), " "))
	if prompt == "" {
		if fi, _ := os.Stdin.Stat(); fi.Mode()&os.ModeCharDevice == 0 {
			b, _ := io.ReadAll(os.Stdin)
			prompt = strings.TrimSpace(string(b))
		}
	}
	if prompt == "" {
		die("a prompt is required (args or stdin): Air starts terminal sessions only with a prompt")
	}

	req := map[string]any{
		"v": 1, "method": "launch", "project": project,
		"launchTargetId": *target, "interactionSurfaceId": *surface,
		"prompt": prompt, "start": "run",
	}
	for k, v := range map[string]string{"title": *title, "model": *model, "effort": *effort} {
		if v != "" {
			req[k] = v
		}
	}
	reply := call(sock, req)
	fmt.Println(reply)
	if !strings.Contains(reply, `"accepted"`) {
		os.Exit(1)
	}
}

// pickInstance finds a live IDE whose open projects contain cwd; the deepest match wins.
func pickInstance(cwd string) (string, string) {
	files, _ := filepath.Glob(filepath.Join(os.Getenv("HOME"), ".local/share/JetBrains/air/launch/*.json"))
	bestSock, bestHost := "", ""
	for _, f := range files {
		var in instance
		b, err := os.ReadFile(f)
		if err != nil || json.Unmarshal(b, &in) != nil || syscall.Kill(in.Pid, 0) != nil {
			continue
		}
		var hosts struct {
			Hosts []string `json:"hosts"`
		}
		if json.Unmarshal([]byte(call(in.Socket, map[string]any{"v": 1, "method": "hosts"})), &hosts) != nil {
			continue
		}
		for _, h := range hosts.Hosts {
			if (cwd == h || strings.HasPrefix(cwd, h+"/")) && len(h) > len(bestHost) {
				bestSock, bestHost = in.Socket, h
			}
		}
	}
	if bestSock == "" {
		die("no running Air IDE has a project containing " + cwd)
	}
	return bestSock, bestHost
}

// call runs one request over the local-peer v2 handshake and returns the first reply line.
func call(sock string, req map[string]any) string {
	conn, err := net.DialTimeout("unix", sock, 5*time.Second)
	if err != nil {
		die("connect " + sock + ": " + err.Error())
	}
	defer conn.Close()
	// Consent dialogs block the reply until the user answers.
	_ = conn.SetDeadline(time.Now().Add(3 * time.Minute))
	r := bufio.NewReader(conn)

	send(conn, map[string]any{"proto": "local-peer", "v": 2})
	var greet struct {
		Nonce string `json:"nonce"`
	}
	line, err := r.ReadString('\n')
	if err != nil || json.Unmarshal([]byte(line), &greet) != nil || greet.Nonce == "" {
		die("bad greeting: " + strings.TrimSpace(line))
	}
	send(conn, map[string]any{"nonce": greet.Nonce, "request": req})
	line, err = r.ReadString('\n')
	if err != nil && line == "" {
		die("read reply: " + err.Error())
	}
	return strings.TrimSpace(line)
}

func send(w io.Writer, v any) {
	b, _ := json.Marshal(v)
	if _, err := w.Write(append(b, '\n')); err != nil {
		die("write: " + err.Error())
	}
}

func die(msg string) {
	fmt.Fprintln(os.Stderr, "air-new:", msg)
	os.Exit(1)
}
