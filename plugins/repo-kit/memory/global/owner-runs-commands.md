- When the owner has to run a command (admin steps such as `rk github apply`, `rk configure`, `gh secret set`,
  anything in WSL or on a server), give the plain command for their own terminal, not the `! cmd` prefix, and
  review the output they report back.
- Never run commands in WSL, use SSH keys, or connect to servers yourself.
- Never open key files (age keys, `.pem` files) or decrypted secrets, not even to check them. Use commands that
  print no secrets, or ask the owner to run one and paste the result.
