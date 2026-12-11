import { headers } from "next/headers";
import { OwnerAccess } from "./owner-access";

export default async function Home() {
  await headers();
  return <OwnerAccess />;
}
