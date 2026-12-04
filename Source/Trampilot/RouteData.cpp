#include "RouteData.h"

#include "Algo/BinarySearch.h"
#include "Dom/JsonObject.h"
#include "Misc/FileHelper.h"
#include "Serialization/JsonReader.h"
#include "Serialization/JsonSerializer.h"

namespace
{
	void ReadPoints(const TSharedPtr<FJsonObject>& Obj, const TCHAR* Field, TArray<FVector2D>& Out)
	{
		const TArray<TSharedPtr<FJsonValue>>* Arr = nullptr;
		if (!Obj->TryGetArrayField(Field, Arr) || !Arr)
		{
			return;
		}
		Out.Reserve(Arr->Num());
		for (const TSharedPtr<FJsonValue>& Value : *Arr)
		{
			const TArray<TSharedPtr<FJsonValue>>* Pair = nullptr;
			if (Value.IsValid() && Value->TryGetArray(Pair) && Pair && Pair->Num() >= 2)
			{
				Out.Emplace((*Pair)[0]->AsNumber(), (*Pair)[1]->AsNumber());
			}
		}
	}

	/** Track points: [east, north] or [east, north, height]. */
	void ReadPoints3D(const TSharedPtr<FJsonObject>& Obj, const TCHAR* Field, TArray<FVector>& Out)
	{
		const TArray<TSharedPtr<FJsonValue>>* Arr = nullptr;
		if (!Obj->TryGetArrayField(Field, Arr) || !Arr)
		{
			return;
		}
		Out.Reserve(Arr->Num());
		for (const TSharedPtr<FJsonValue>& Value : *Arr)
		{
			const TArray<TSharedPtr<FJsonValue>>* Point = nullptr;
			if (Value.IsValid() && Value->TryGetArray(Point) && Point && Point->Num() >= 2)
			{
				Out.Emplace((*Point)[0]->AsNumber(), (*Point)[1]->AsNumber(), Point->Num() >= 3 ? (*Point)[2]->AsNumber() : 0.0);
			}
		}
	}

	const TArray<TSharedPtr<FJsonValue>>& GetArray(const TSharedPtr<FJsonObject>& Obj, const TCHAR* Field)
	{
		static const TArray<TSharedPtr<FJsonValue>> Empty;
		const TArray<TSharedPtr<FJsonValue>>* Arr = nullptr;
		return (Obj->TryGetArrayField(Field, Arr) && Arr) ? *Arr : Empty;
	}
}

bool FRouteData::LoadFromFile(const FString& Path, FRouteData& Out, FString& OutError)
{
	FString Text;
	if (!FFileHelper::LoadFileToString(Text, *Path))
	{
		OutError = FString::Printf(TEXT("Cannot read route file %s"), *Path);
		return false;
	}

	TSharedPtr<FJsonObject> Root;
	const TSharedRef<TJsonReader<>> Reader = TJsonReaderFactory<>::Create(Text);
	if (!FJsonSerializer::Deserialize(Reader, Root) || !Root.IsValid())
	{
		OutError = FString::Printf(TEXT("Route file %s is not valid JSON"), *Path);
		return false;
	}

	Out = FRouteData();
	Root->TryGetStringField(TEXT("name"), Out.Name);
	Root->TryGetStringField(TEXT("attribution"), Out.Attribution);
	Root->TryGetNumberField(TEXT("version"), Out.Version);
	const TSharedPtr<FJsonObject>* Origin = nullptr;
	if (Root->TryGetObjectField(TEXT("origin"), Origin) && Origin)
	{
		(*Origin)->TryGetNumberField(TEXT("lat"), Out.Latitude);
		(*Origin)->TryGetNumberField(TEXT("lon"), Out.Longitude);
	}

	for (const TSharedPtr<FJsonValue>& TrackValue : GetArray(Root, TEXT("tracks")))
	{
		const TSharedPtr<FJsonObject> T = TrackValue->AsObject();
		if (!T.IsValid())
		{
			continue;
		}
		FRouteTrack& Track = Out.Tracks.AddDefaulted_GetRef();
		T->TryGetStringField(TEXT("id"), Track.Id);
		T->TryGetStringField(TEXT("line"), Track.Line);
		T->TryGetNumberField(TEXT("length"), Track.Length);
		ReadPoints3D(T, TEXT("points"), Track.Points);
		for (const TSharedPtr<FJsonValue>& StopValue : GetArray(T, TEXT("stops")))
		{
			const TSharedPtr<FJsonObject> S = StopValue->AsObject();
			if (!S.IsValid())
			{
				continue;
			}
			FRouteStop& Stop = Track.Stops.AddDefaulted_GetRef();
			S->TryGetStringField(TEXT("name"), Stop.Name);
			S->TryGetNumberField(TEXT("s"), Stop.S);
			S->TryGetNumberField(TEXT("e"), Stop.EastNorth.X);
			S->TryGetNumberField(TEXT("n"), Stop.EastNorth.Y);
		}
	}

	for (const TSharedPtr<FJsonValue>& BuildingValue : GetArray(Root, TEXT("buildings")))
	{
		const TSharedPtr<FJsonObject> B = BuildingValue->AsObject();
		if (!B.IsValid())
		{
			continue;
		}
		FRouteBuilding Building;
		B->TryGetNumberField(TEXT("h"), Building.Height);
		int32 Canopy = 0;
		Building.bCanopy = B->TryGetNumberField(TEXT("c"), Canopy) && Canopy != 0;
		ReadPoints(B, TEXT("p"), Building.Footprint);
		if (Building.Footprint.Num() >= 3)
		{
			Out.Buildings.Add(MoveTemp(Building));
		}
	}

	for (const TSharedPtr<FJsonValue>& RoadValue : GetArray(Root, TEXT("roads")))
	{
		const TSharedPtr<FJsonObject> R = RoadValue->AsObject();
		if (!R.IsValid())
		{
			continue;
		}
		FRouteRoad Road;
		R->TryGetStringField(TEXT("type"), Road.Type);
		R->TryGetStringField(TEXT("name"), Road.Name);
		R->TryGetNumberField(TEXT("w"), Road.Width);
		ReadPoints(R, TEXT("p"), Road.Points);
		if (Road.Points.Num() >= 2)
		{
			Out.Roads.Add(MoveTemp(Road));
		}
	}

	if (Out.Tracks.Num() == 0)
	{
		OutError = FString::Printf(TEXT("Route file %s contains no tracks"), *Path);
		return false;
	}
	return true;
}

bool FStreetData::LoadPavement(const FString& Path, FStreetData& Out)
{
	FString Text;
	if (!FFileHelper::LoadFileToString(Text, *Path))
	{
		return false;
	}
	TSharedPtr<FJsonObject> Root;
	const TSharedRef<TJsonReader<>> Reader = TJsonReaderFactory<>::Create(Text);
	if (!FJsonSerializer::Deserialize(Reader, Root) || !Root.IsValid())
	{
		return false;
	}
	Root->TryGetNumberField(TEXT("lift"), Out.PavementLift);
	const TArray<TSharedPtr<FJsonValue>>* Items = nullptr;
	if (Root->TryGetArrayField(TEXT("vertices"), Items) && Items)
	{
		Out.PavementVertices.Reserve(Items->Num() / 3);
		for (int32 Index = 0; Index + 2 < Items->Num(); Index += 3)
		{
			Out.PavementVertices.Emplace((*Items)[Index]->AsNumber() / 100.0, (*Items)[Index + 1]->AsNumber() / 100.0, (*Items)[Index + 2]->AsNumber() / 100.0);
		}
	}
	if (Root->TryGetArrayField(TEXT("triangles"), Items) && Items)
	{
		Out.PavementTriangles.Reserve(Items->Num());
		for (const TSharedPtr<FJsonValue>& Item : *Items)
		{
			Out.PavementTriangles.Add(int32(Item->AsNumber()));
		}
	}
	if (Root->TryGetArrayField(TEXT("edges"), Items) && Items)
	{
		for (const TSharedPtr<FJsonValue>& Item : *Items)
		{
			const TArray<TSharedPtr<FJsonValue>>* Row = nullptr;
			if (Item->TryGetArray(Row) && Row && Row->Num() >= 9)
			{
				auto N = [Row](int32 Index) { return (*Row)[Index]->AsNumber(); };
				Out.PavementEdges.Add({ FVector(N(0), N(1), N(2)), FVector(N(3), N(4), N(5)), FVector2D(N(6), N(7)), N(8) > 0.5 });
			}
		}
	}
	return Out.PavementTriangles.Num() > 0;
}

bool FStreetData::LoadMarkings(const FString& Path, FStreetData& Out)
{
	FString Text;
	TSharedPtr<FJsonObject> Root;
	if (!FFileHelper::LoadFileToString(Text, *Path) || !FJsonSerializer::Deserialize(TJsonReaderFactory<>::Create(Text), Root) || !Root.IsValid())
	{
		return false;
	}
	const TArray<TSharedPtr<FJsonValue>>* Items = nullptr;
	if (Root->TryGetArrayField(TEXT("lines"), Items) && Items)
	{
		for (const TSharedPtr<FJsonValue>& Item : *Items)
		{
			const TArray<TSharedPtr<FJsonValue>>* Row = nullptr;
			if (Item->TryGetArray(Row) && Row && Row->Num() >= 7)
			{
				auto N = [Row](int32 Index) { return (*Row)[Index]->AsNumber(); };
				Out.Markings.Add({ FVector(N(0), N(1), N(2)), FVector(N(3), N(4), N(5)), N(6) });
			}
		}
	}
	return Out.Markings.Num() > 0;
}

bool FStreetData::LoadFromFile(const FString& Path, FStreetData& Out)
{
	Out = FStreetData();
	FString Text;
	if (!FFileHelper::LoadFileToString(Text, *Path))
	{
		return false;
	}
	TSharedPtr<FJsonObject> Root;
	const TSharedRef<TJsonReader<>> Reader = TJsonReaderFactory<>::Create(Text);
	if (!FJsonSerializer::Deserialize(Reader, Root) || !Root.IsValid())
	{
		return false;
	}

	// Every entry is an array of numbers; Row() returns them, or an empty array for anything else.
	auto Row = [](const TSharedPtr<FJsonValue>& Value)
	{
		TArray<double> Numbers;
		const TArray<TSharedPtr<FJsonValue>>* Items = nullptr;
		if (Value.IsValid() && Value->TryGetArray(Items) && Items)
		{
			for (const TSharedPtr<FJsonValue>& Item : *Items)
			{
				double Number = 0.0;
				if (!Item.IsValid() || !Item->TryGetNumber(Number))
				{
					return TArray<double>();
				}
				Numbers.Add(Number);
			}
		}
		return Numbers;
	};

	for (const TSharedPtr<FJsonValue>& Value : GetArray(Root, TEXT("trees")))
	{
		const TArray<double> N = Row(Value);
		if (N.Num() >= 6)
		{
			const int32 Kind = FMath::Clamp(int32(N[5] + 0.5), 0, 11);
			Out.Trees.Add({ FVector(N[0], N[1], N[2]), N[3], N[4], Kind == 1, Kind });
		}
	}
	for (const TSharedPtr<FJsonValue>& Value : GetArray(Root, TEXT("lamps")))
	{
		const TArray<double> N = Row(Value);
		if (N.Num() >= 4)
		{
			Out.Lamps.Add({ FVector(N[0], N[1], N[2]), N[3] });
		}
	}
	for (const TSharedPtr<FJsonValue>& Value : GetArray(Root, TEXT("masts")))
	{
		const TArray<double> N = Row(Value);
		if (N.Num() >= 4)
		{
			Out.Masts.Add({ FVector(N[0], N[1], N[2]), N[3] });
		}
	}
	for (const TSharedPtr<FJsonValue>& Value : GetArray(Root, TEXT("shelters")))
	{
		const TArray<double> N = Row(Value);
		if (N.Num() >= 6)
		{
			Out.Shelters.Add({ FVector(N[0], N[1], N[2]), N[3], N[4], N[5] });
		}
	}
	for (const TSharedPtr<FJsonValue>& Value : GetArray(Root, TEXT("crossings")))
	{
		const TArray<double> N = Row(Value);
		if (N.Num() >= 6)
		{
			Out.Crossings.Add({ FVector(N[0], N[1], N[2]), N[3], N[4], N[5] });
		}
	}
	const TSharedPtr<FJsonObject>* Furniture = nullptr;
	if (Root->TryGetObjectField(TEXT("furniture"), Furniture) && Furniture)
	{
		auto Read = [&](const TCHAR* Field, TArray<FFurniture>& Into)
		{
			for (const TSharedPtr<FJsonValue>& Value : GetArray(*Furniture, Field))
			{
				const TArray<double> N = Row(Value);
				if (N.Num() >= 4)
				{
					Into.Add({ FVector(N[0], N[1], N[2]), N[3], N.Num() >= 5 ? N[4] : 0.0 });
				}
			}
		};
		Read(TEXT("seats"), Out.Seats);
		Read(TEXT("bins"), Out.Bins);
		Read(TEXT("posters"), Out.Posters);
		Read(TEXT("tickets"), Out.Tickets);
		Read(TEXT("displays"), Out.Displays);
	}
	for (const TCHAR* Field : { TEXT("street_signs"), TEXT("house_numbers"), TEXT("shop_signs") })
	{
		TArray<FStreetSign>& Into = FCString::Strcmp(Field, TEXT("street_signs")) == 0 ? Out.StreetSigns
			: FCString::Strcmp(Field, TEXT("house_numbers")) == 0 ? Out.HouseNumbers : Out.ShopSigns;
		for (const TSharedPtr<FJsonValue>& Value : GetArray(Root, Field))
		{
			const TArray<TSharedPtr<FJsonValue>>* Items = nullptr;
			if (Value.IsValid() && Value->TryGetArray(Items) && Items && Items->Num() >= 5)
			{
				Into.Add({ FVector((*Items)[0]->AsNumber(), (*Items)[1]->AsNumber(), (*Items)[2]->AsNumber()),
					(*Items)[3]->AsNumber(), (*Items)[4]->AsString() });
			}
		}
	}
	for (const TCHAR* Field : { TEXT("gratings"), TEXT("manholes"), TEXT("bicycles") })
	{
		TArray<FFurniture>& Into = FCString::Strcmp(Field, TEXT("gratings")) == 0 ? Out.Gratings
			: FCString::Strcmp(Field, TEXT("manholes")) == 0 ? Out.Manholes : Out.Bicycles;
		for (const TSharedPtr<FJsonValue>& Value : GetArray(Root, Field))
		{
			const TArray<double> N = Row(Value);
			if (N.Num() >= 4)
			{
				Into.Add({ FVector(N[0], N[1], N[2]), N[3], 0.0 });
			}
		}
	}
	for (const TSharedPtr<FJsonValue>& Value : GetArray(Root, TEXT("fountains")))
	{
		const TArray<double> N = Row(Value);
		if (N.Num() >= 6)
		{
			Out.Fountains.Add({ FVector(N[0], N[1], N[2]), N[3], int32(N[4]), int32(N[5]) });
		}
	}
	auto Polyline = [&Row](const TSharedPtr<FJsonValue>& Value)
	{
		TArray<FVector> Points;
		const TArray<TSharedPtr<FJsonValue>>* Items = nullptr;
		if (Value.IsValid() && Value->TryGetArray(Items) && Items)
		{
			for (const TSharedPtr<FJsonValue>& Item : *Items)
			{
				const TArray<double> N = Row(Item);
				if (N.Num() >= 3)
				{
					Points.Emplace(N[0], N[1], N[2]);
				}
			}
		}
		return Points;
	};
	for (const TSharedPtr<FJsonValue>& Value : GetArray(Root, TEXT("wires")))
	{
		TArray<FVector> Points = Polyline(Value);
		if (Points.Num() >= 2)
		{
			Out.Wires.Add(MoveTemp(Points));
		}
	}
	for (const TSharedPtr<FJsonValue>& Value : GetArray(Root, TEXT("spans")))
	{
		const TArray<FVector> Points = Polyline(Value);
		if (Points.Num() >= 2)
		{
			Out.Spans.Emplace(Points[0], Points.Last());
		}
	}
	return true;
}

namespace
{
	/** The numbers of a JSON array; empty if the value is anything else. */
	TArray<double> NumbersOf(const TSharedPtr<FJsonValue>& Value)
	{
		TArray<double> Numbers;
		const TArray<TSharedPtr<FJsonValue>>* Items = nullptr;
		if (Value.IsValid() && Value->TryGetArray(Items) && Items)
		{
			for (const TSharedPtr<FJsonValue>& Item : *Items)
			{
				double Number = 0.0;
				if (Item.IsValid() && Item->TryGetNumber(Number))
				{
					Numbers.Add(Number);
				}
			}
		}
		return Numbers;
	}

	void ReadNetwork(const TSharedPtr<FJsonObject>& Root, const TCHAR* Field, FTrafficData::FNetwork& Out)
	{
		const TSharedPtr<FJsonObject>* Network = nullptr;
		if (!Root->TryGetObjectField(Field, Network) || !Network)
		{
			return;
		}
		for (const TSharedPtr<FJsonValue>& Value : GetArray(*Network, TEXT("nodes")))
		{
			const TArray<double> N = NumbersOf(Value);
			Out.Nodes.Add(N.Num() >= 3 ? FVector(N[0], N[1], N[2]) : FVector::ZeroVector);
		}
		Out.EdgesAtNode.SetNum(Out.Nodes.Num());
		for (const TSharedPtr<FJsonValue>& Value : GetArray(*Network, TEXT("edges")))
		{
			const TSharedPtr<FJsonObject> E = Value->AsObject();
			if (!E.IsValid())
			{
				continue;
			}
			FTrafficData::FEdge Edge;
			E->TryGetNumberField(TEXT("a"), Edge.A);
			E->TryGetNumberField(TEXT("b"), Edge.B);
			E->TryGetNumberField(TEXT("speed"), Edge.SpeedKmh);
			for (const TSharedPtr<FJsonValue>& Point : GetArray(E, TEXT("points")))
			{
				const TArray<double> N = NumbersOf(Point);
				if (N.Num() >= 3)
				{
					const FVector P(N[0], N[1], N[2]);
					Edge.Along.Add(Edge.Points.Num() > 0 ? Edge.Along.Last() + FVector::Dist(Edge.Points.Last(), P) : 0.0);
					Edge.Points.Add(P);
				}
			}
			if (Edge.Points.Num() < 2 || !Out.Nodes.IsValidIndex(Edge.A) || !Out.Nodes.IsValidIndex(Edge.B) || Edge.Along.Last() < 1.0)
			{
				continue;
			}
			Edge.Length = Edge.Along.Last();
			const int32 Index = Out.Edges.Add(MoveTemp(Edge));
			Out.EdgesAtNode[Out.Edges[Index].A].Add(Index);
			Out.EdgesAtNode[Out.Edges[Index].B].AddUnique(Index);
		}
	}
}

void FTrafficData::FNetwork::Sample(int32 EdgeIndex, double Distance, bool bForward, FVector& OutPosition, FVector& OutDirection) const
{
	const FEdge& Edge = Edges[EdgeIndex];
	const double S = FMath::Clamp(Distance, 0.0, Edge.Length);
	int32 Segment = Algo::UpperBound(Edge.Along, S) - 1;
	Segment = FMath::Clamp(Segment, 0, Edge.Points.Num() - 2);
	const double Span = FMath::Max(Edge.Along[Segment + 1] - Edge.Along[Segment], 1e-6);
	const FVector& P0 = Edge.Points[Segment];
	const FVector& P1 = Edge.Points[Segment + 1];
	OutPosition = FMath::Lerp(P0, P1, (S - Edge.Along[Segment]) / Span);
	OutDirection = (P1 - P0).GetSafeNormal() * (bForward ? 1.0 : -1.0);
}

int32 FTrafficData::FNetwork::NextEdge(int32 Edge, int32 Node, uint32& Seed) const
{
	const TArray<int32>& Choices = EdgesAtNode[Node];
	if (Choices.Num() <= 1)
	{
		return Edge;   // dead end: turn round
	}
	Seed = Seed * 1664525u + 1013904223u;
	int32 Pick = Choices[(Seed >> 10) % Choices.Num()];
	if (Pick == Edge)
	{
		Pick = Choices[((Seed >> 10) + 1) % Choices.Num()];
	}
	return Pick;
}

bool FTrafficData::LoadFromFile(const FString& Path, FTrafficData& Out)
{
	Out = FTrafficData();
	FString Text;
	if (!FFileHelper::LoadFileToString(Text, *Path))
	{
		return false;
	}
	TSharedPtr<FJsonObject> Root;
	const TSharedRef<TJsonReader<>> Reader = TJsonReaderFactory<>::Create(Text);
	if (!FJsonSerializer::Deserialize(Reader, Root) || !Root.IsValid())
	{
		return false;
	}
	auto ReadSpots = [&Root](const TCHAR* Field, TArray<FSpot>& Spots)
	{
		for (const TSharedPtr<FJsonValue>& Value : GetArray(Root, Field))
		{
			const TArray<double> N = NumbersOf(Value);
			if (N.Num() >= 4)
			{
				Spots.Add({ FVector(N[0], N[1], N[2]), N[3] });
			}
		}
	};
	ReadSpots(TEXT("parked"), Out.Parked);
	ReadSpots(TEXT("waiting"), Out.Waiting);
	const TSharedPtr<FJsonObject>* Recorded = nullptr;
	if (Root->TryGetObjectField(TEXT("recorded"), Recorded) && Recorded)
	{
		(*Recorded)->TryGetNumberField(TEXT("length"), Out.DriveLoopSeconds);
		for (const TSharedPtr<FJsonValue>& Value : GetArray(*Recorded, TEXT("cars")))
		{
			const TSharedPtr<FJsonObject> Car = Value->AsObject();
			if (!Car.IsValid())
			{
				continue;
			}
			FDrive Drive;
			Car->TryGetNumberField(TEXT("start"), Drive.Start);
			for (const TSharedPtr<FJsonValue>& Sample : GetArray(Car, TEXT("path")))
			{
				const TArray<double> N = NumbersOf(Sample);
				if (N.Num() >= 4)
				{
					Drive.Points.Emplace(N[0], N[1], N[2]);
					Drive.CompassDeg.Add(float(N[3]));
				}
			}
			if (Drive.Points.Num() >= 2)
			{
				Out.Drives.Add(MoveTemp(Drive));
			}
		}
	}
	for (const TSharedPtr<FJsonValue>& Value : GetArray(Root, TEXT("signals")))
	{
		const TSharedPtr<FJsonObject> Item = Value->AsObject();
		if (!Item.IsValid())
		{
			continue;
		}
		FSignal Signal;
		const TArray<double> At = NumbersOf(Item->TryGetField(TEXT("at")));
		if (At.Num() < 3)
		{
			continue;
		}
		Signal.Position = FVector(At[0], At[1], At[2]);
		Item->TryGetNumberField(TEXT("heading"), Signal.HeadingDeg);
		Item->TryGetNumberField(TEXT("start"), Signal.Start);
		for (const TSharedPtr<FJsonValue>& Step : GetArray(Item, TEXT("steps")))
		{
			const TArray<TSharedPtr<FJsonValue>>* Pair = nullptr;
			if (Step->TryGetArray(Pair) && Pair && Pair->Num() >= 2)
			{
				const FString Colour = (*Pair)[1]->AsString();
				Signal.Steps.Emplace((*Pair)[0]->AsNumber(), Colour.IsEmpty() ? TEXT('r') : Colour[0]);
			}
		}
		if (Signal.Steps.Num() > 0)
		{
			Out.Signals.Add(MoveTemp(Signal));
		}
	}
	for (const TSharedPtr<FJsonValue>& Value : GetArray(Root, TEXT("tram_signals")))
	{
		const TSharedPtr<FJsonObject> Item = Value->AsObject();
		if (!Item.IsValid())
		{
			continue;
		}
		FTramSignal Signal;
		Item->TryGetNumberField(TEXT("track"), Signal.Track);
		Item->TryGetNumberField(TEXT("s"), Signal.S);
		Item->TryGetNumberField(TEXT("start"), Signal.Start);
		for (const TSharedPtr<FJsonValue>& Step : GetArray(Item, TEXT("steps")))
		{
			const TArray<TSharedPtr<FJsonValue>>* Pair = nullptr;
			if (Step->TryGetArray(Pair) && Pair && Pair->Num() >= 2)
			{
				const FString Colour = (*Pair)[1]->AsString();
				Signal.Steps.Emplace((*Pair)[0]->AsNumber(), Colour.IsEmpty() ? TEXT('r') : Colour[0]);
			}
		}
		if (Signal.Steps.Num() > 0)
		{
			Out.TramSignals.Add(MoveTemp(Signal));
		}
	}
	ReadNetwork(Root, TEXT("drive"), Out.Drive);
	ReadNetwork(Root, TEXT("walk"), Out.Walk);
	return true;
}

bool FFacadeData::LoadFromFile(const FString& Path, FFacadeData& Out)
{
	Out = FFacadeData();
	FString Text;
	if (!FFileHelper::LoadFileToString(Text, *Path))
	{
		return false;
	}
	TSharedPtr<FJsonObject> Root;
	const TSharedRef<TJsonReader<>> Reader = TJsonReaderFactory<>::Create(Text);
	if (!FJsonSerializer::Deserialize(Reader, Root) || !Root.IsValid())
	{
		return false;
	}

	auto Numbers = [](const TSharedPtr<FJsonObject>& Obj, const TCHAR* Field)
	{
		TArray<double> Result;
		for (const TSharedPtr<FJsonValue>& Value : GetArray(Obj, Field))
		{
			double Number = 0.0;
			if (Value.IsValid() && Value->TryGetNumber(Number))
			{
				Result.Add(Number);
			}
		}
		return Result;
	};

	TMap<FString, int32> ComponentIndex;
	const TSharedPtr<FJsonObject>* Components = nullptr;
	if (Root->TryGetObjectField(TEXT("components"), Components) && Components)
	{
		for (const auto& Pair : (*Components)->Values)
		{
			const TSharedPtr<FJsonObject>* Spec = nullptr;
			if (!Pair.Value.IsValid() || !Pair.Value->TryGetObject(Spec) || !Spec)
			{
				continue;
			}
			FComponent& Component = Out.Components.AddDefaulted_GetRef();
			Component.Name = FString(Pair.Key);
			(*Spec)->TryGetStringField(TEXT("mesh"), Component.Mesh);
			(*Spec)->TryGetStringField(TEXT("primary"), Component.Primary);
			(*Spec)->TryGetStringField(TEXT("secondary"), Component.Secondary);
			(*Spec)->TryGetNumberField(TEXT("glass"), Component.Glass);
			const TArray<double> Size = Numbers(*Spec, TEXT("size"));
			if (Size.Num() >= 2 && Size[0] > 0.0 && Size[1] > 0.0)
			{
				Component.Size = FVector2D(Size[0], Size[1]);
			}
			ComponentIndex.Add(Component.Name, Out.Components.Num() - 1);
		}
	}

	for (const TSharedPtr<FJsonValue>& BuildingValue : GetArray(Root, TEXT("buildings")))
	{
		const TSharedPtr<FJsonObject> B = BuildingValue->AsObject();
		if (!B.IsValid())
		{
			continue;
		}
		FBuilding& Building = Out.Buildings.AddDefaulted_GetRef();
		B->TryGetStringField(TEXT("id"), Building.Id);
		const TSharedPtr<FJsonObject>* Colours = nullptr;
		if (B->TryGetObjectField(TEXT("colours"), Colours) && Colours)
		{
			for (const auto& Pair : (*Colours)->Values)
			{
				const TArray<double> Rgb = Numbers(*Colours, *FString(Pair.Key));
				if (Rgb.Num() >= 3)
				{
					Building.Colours.Add(FString(Pair.Key), FLinearColor(float(Rgb[0]), float(Rgb[1]), float(Rgb[2])));
				}
			}
		}
		for (const TSharedPtr<FJsonValue>& FacadeValue : GetArray(B, TEXT("facades")))
		{
			const TSharedPtr<FJsonObject> F = FacadeValue->AsObject();
			if (!F.IsValid())
			{
				continue;
			}
			const TArray<double> Origin = Numbers(F, TEXT("origin"));
			const TArray<double> Direction = Numbers(F, TEXT("direction"));
			if (Origin.Num() < 3 || Direction.Num() < 2)
			{
				continue;
			}
			FFacade Facade;
			Facade.Origin = FVector(Origin[0], Origin[1], Origin[2]);
			Facade.Direction = FVector2D(Direction[0], Direction[1]).GetSafeNormal();
			for (const TSharedPtr<FJsonValue>& RuleValue : GetArray(F, TEXT("rules")))
			{
				const TSharedPtr<FJsonObject> R = RuleValue->AsObject();
				FString ComponentName;
				if (!R.IsValid() || !R->TryGetStringField(TEXT("component"), ComponentName) || !ComponentIndex.Contains(ComponentName))
				{
					continue;
				}
				FRule Rule;
				Rule.Component = ComponentIndex[ComponentName];
				Rule.Columns = Numbers(R, TEXT("columns"));
				Rule.Rows = Numbers(R, TEXT("rows"));
				const TArray<double> Size = Numbers(R, TEXT("size"));
				if (Size.Num() >= 2)
				{
					Rule.Size = FVector2D(Size[0], Size[1]);
				}
				const TArray<double> Span = Numbers(R, TEXT("span"));
				if (Span.Num() >= 2)
				{
					Rule.bSpan = true;
					Rule.SpanStart = Span[0];
					Rule.SpanEnd = Span[1];
				}
				for (const TSharedPtr<FJsonValue>& SkipValue : GetArray(R, TEXT("skip")))
				{
					const TArray<TSharedPtr<FJsonValue>>* Cell = nullptr;
					if (SkipValue.IsValid() && SkipValue->TryGetArray(Cell) && Cell && Cell->Num() >= 2)
					{
						Rule.Skip.Add(int32((*Cell)[0]->AsNumber()) * 65536 + int32((*Cell)[1]->AsNumber()));
					}
				}
				if (Rule.Rows.Num() > 0 && (Rule.bSpan || Rule.Columns.Num() > 0))
				{
					Facade.Rules.Add(MoveTemp(Rule));
				}
			}
			if (Facade.Rules.Num() > 0)
			{
				Building.Facades.Add(MoveTemp(Facade));
			}
		}
	}
	return Out.Components.Num() > 0 && Out.Buildings.Num() > 0;
}
